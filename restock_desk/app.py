"""Mobile Restock Desk. Run with python app.py --demo or --live."""
import argparse, datetime as dt, hashlib, json, logging, os, secrets, time, threading
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from jinja2 import Environment, FileSystemLoader, select_autoescape
from urllib.parse import parse_qs, urlencode, quote
from api_client import Sandbox, APIError
from connection import api_key, base_url
from decision import recommend, boolean
from detector import detect, prepare
from finance import Costs

ROOT=Path(__file__).resolve().parent
MARKS={'no_call':'No call','needs_review':'Needs review','call':'Contact requested'}
PAGE=8
ACTIONS={"CALL":"Contact candidates", "REVIEW":"Review", "WAIT":"Wait", "NO_CALL":"No call"}
LOG=logging.getLogger('uvicorn.error')

def evidence_version(rows,mid,date):
    return hashlib.sha256(json.dumps(prepare(rows,mid,date),sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def safe_failure(exc):
    # APIError from our client contains only endpoint/status/allowlisted details.
    if isinstance(exc,APIError): return str(exc)
    if isinstance(exc,RuntimeError) and str(exc).startswith('Incomplete LLM response:'):
        reason=str(exc).rsplit(':',1)[-1].strip()
        return 'Incomplete LLM response: '+(reason if reason in ('max_tokens','stop_sequence','tool_use','pause_turn','refusal','None') else 'unexpected stop reason')
    return 'Unexpected response or schema ('+type(exc).__name__+')'


def iso(value):
    try: return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except (ValueError,TypeError): return None

def soldout_day(task):
    """Normalize documented CSV date and observed live timestamp; do not invent dates."""
    values=[iso(task[k]) for k in ('sold_out_date','sold_out_at') if task.get(k) not in (None,'')]
    return values[0] if values and None not in values and len(set(values))==1 else None

def normalize_task(task, today=None):
    day = soldout_day(task)
    source = task.get('sold_out_date_source') or 'explicit_date'
    # /soldouts/today is defined as today's events on the team clock.
    # Its display timestamp need not include a calendar date. Never replace
    # an invalid explicit date or conflicting dates with a guessed date.
    raw_date = task.get('sold_out_date')
    raw_at = task.get('sold_out_at')
    if day is None and today and raw_date in (None, '') and iso(raw_at) is None:
        raw = str(raw_at or '')
        import re
        if not re.search(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}', raw):
            day, source = today, 'today_endpoint_team_date'
    return {**task, 'sold_out_date': day, 'sold_out_date_source': source if day else 'unavailable'}

def team_day(me,tasks,override=None):
    if override:
        if not iso(override): raise APIError('Invalid configured team date')
        return iso(override)
    for key in ('team_date','team_time','team_now','team_clock','now','today'):
        value=me.get(key)
        if isinstance(value,dict):
            value=next((value[k] for k in ('date','iso','now','datetime','timestamp') if k in value),None)
        if iso(value): return iso(value)
    days={soldout_day(t) for t in tasks}
    if len(days)==1 and None not in days: return days.pop()
    raise APIError('Cannot establish team date; inspect /me and set GROUPON_TEAM_DATE explicitly.')

def unwrap(value):
    return value.get('data',value) if isinstance(value,dict) else value

class Store:
    def __init__(self,mode,client=None,fixture=None):
        self.mode,self.api=mode,client
        self.demo=fixture if fixture is not None else json.loads((ROOT/'fixtures/demo.json').read_text()) if mode=='demo' else None
        self.cache={}; self.marks={}; self.online={}; self.online_versions={}; self.queue_loaded_at=None; self.llm_attempts=0; self.llm_budget_exhausted=False; self.lock=threading.RLock()
        self.model=json.loads((ROOT/'model.json').read_text())
        self.costs=Costs(float(os.getenv('REP_HOURLY_GBP','30')),float(os.getenv('TASK_MINUTES','12')),float(os.getenv('EXTRA_REFUND_GBP','0')))
        self.suppressed=json.loads((ROOT/'routing/config/routing.json').read_text())['suppressed_deal_ids']

    def cached(self,key,fn,ttl=180):
        with self.lock:
            now=time.monotonic()
            if key in self.cache and now-self.cache[key][0]<ttl: return self.cache[key][1]
            value=fn(); self.cache[key]=(time.monotonic(),value); return value

    def queue(self):
        if self.demo is not None: return self.demo['as_of'],self.demo['tasks'],self.demo['reps']
        def read():
            me=unwrap(self.api.request('/me')); raw_tasks=self.api.pages('/soldouts/today'); reps=self.api.pages('/reps')
            date=team_day(me,raw_tasks,os.getenv('GROUPON_TEAM_DATE'))
            tasks=[normalize_task(t,date) for t in raw_tasks]
            self.queue_loaded_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
            days=sorted({t['sold_out_date'] or 'unknown' for t in tasks})
            LOG.info('Live queue fetched: team_date=%s count=%d sold_out_dates=%s fetched_at=%s',date,len(tasks),','.join(days),self.queue_loaded_at)
            return date,tasks,reps
        return self.cached('queue',read,30)

    def merchant(self,mid):
        if self.demo is not None: return next(r for r in self.demo['merchants'] if r['merchant_id']==mid)
        def fetch():
            m=unwrap(self.api.request('/merchants/'+quote(mid,safe='')))
            if not isinstance(m,dict) or m.get('merchant_id')!=mid: raise APIError('Unexpected merchant detail schema')
            return m
        return self.cached(('merchant',mid),fetch)

    def bundle(self,mid):
        if self.demo is not None:
            return tuple([r for r in self.demo[k] if r['merchant_id']==mid] for k in ('schedules','alerts','text'))
        # Fetch independently so unavailable text never hides valid money data.
        def read(key, fn):
            try:
                return self.cached((key,mid),fn)
            except (APIError,ValueError,TypeError,KeyError,RuntimeError) as exc:
                LOG.warning('Merchant %s %s unavailable: %s',mid,key,safe_failure(exc))
                return None
        return (read('schedules',lambda:self.api.pages('/automation/schedules',merchant_id=mid)),
                read('alerts',lambda:self.api.pages('/automation/alerts',merchant_id=mid)),
                read('text',lambda:self.api.merchant_rows(mid)))

    def rows(self,tasks,date):
        result=[]
        for raw in tasks:
            t=raw if 'sold_out_date_source' in raw else normalize_task(raw)
            mid=t.get('merchant_id',''); m={}; mark=None
            try:
                m=self.merchant(mid); mark=self.marks.get(mid) if self.demo is not None else m.get('mark')
                schedules,alerts,text=self.bundle(mid)
                key=(date,mid)
                finding=None
                try:
                    if text is not None:
                        with self.lock:
                            if key in self.online and self.online_versions.get(key)!=evidence_version(text,mid,date):
                                self.online.pop(key,None); self.online_versions.pop(key,None)
                            finding=self.online.get(key)
                        finding=finding or detect(text,mid,date)
                except (ValueError,KeyError,TypeError,RuntimeError) as exc:
                    LOG.warning('Merchant %s evidence unavailable: %s',mid,safe_failure(exc))
                if finding is None:
                    finding={'mode':'unavailable','status':'error','flags':[]}
                rec=recommend(t,m,self.model,schedules,alerts,finding,date,costs=self.costs,mark=mark,
                    suppressed_deal_ids=self.suppressed)
                # Show a useful *conditional* next action without treating missing
                # routing state as known or granting any suppression permission.
                if self.mode=='live' and rec['reason_code'] in ('CALLBACK_UNKNOWN','ATTEMPTS_UNKNOWN'):
                    unknown=[]; hypothetical=dict(t)
                    if boolean(t.get('callback_promised')) is None:
                        unknown.append('no promised callback'); hypothetical['callback_promised']=False
                    if t.get('failed_attempts') in (None,''):
                        unknown.append('fewer than three failed attempts'); hypothetical['failed_attempts']=0
                    alternative=recommend(hypothetical,m,self.model,schedules,alerts,finding,date,
                        costs=self.costs,mark=mark,suppressed_deal_ids=self.suppressed)
                    rec['conditional']={'action':alternative['action'],'reason':alternative['reason'],
                                        'requires':unknown}
                rec['detector_mode']=finding['mode']
            except (APIError,ValueError,KeyError,TypeError,RuntimeError,StopIteration) as exc:
                LOG.warning('Merchant %s deal %s data unavailable: %s (sold_out_date=%s)',mid,t.get('deal_id'),safe_failure(exc),t.get('sold_out_date'))
                rec={'action':'REVIEW','reason':'Required source unavailable or unexpected schema. No financial recommendation. '+safe_failure(exc),'reason_code':'DATA_UNAVAILABLE','finance':{'net_value':None},'evidence':[],'automation':{},'detector_mode':'unavailable'}
            result.append({'task':t,'merchant':m,'mark':mark,'rec':rec})
        return result

    def change_mark(self,mid,mark,reason,rep):
        with self.lock:
            if self.demo is not None:
                if mark=='clear': self.marks.pop(mid,None)
                else: self.marks[mid]={'mark':mark,'reason':reason,'marked_by':rep}
            else:
                if mark=='clear': self.api.unmark(mid)
                else: self.api.mark(mid,mark,reason,rep)
            self.cache.pop(('merchant',mid),None)

    def analyze(self,mid,date):
        if self.demo is not None: raise APIError('LLM is disabled in demo mode')
        with self.lock:
            _,_,rows=self.bundle(mid)
            if rows is None: raise APIError('Merchant evidence source unavailable')
            version=evidence_version(rows,mid,date)
            if self.online_versions.get((date,mid))!=version:
                self.online.pop((date,mid),None); self.online_versions.pop((date,mid),None)
            if (date,mid) not in self.online:
                if not prepare(rows,mid,date): raise APIError('No eligible merchant text for LLM analysis')
                if self.llm_budget_exhausted or self.llm_attempts>=50: raise APIError('LLM session limit or budget reached')
                self.llm_attempts+=1
                try:
                    self.online[(date,mid)]=detect(rows,mid,date,mode='online',gateway=self.api)
                    self.online_versions[(date,mid)]=version
                except APIError as exc:
                    if 'HTTP 402' in str(exc): self.llm_budget_exhausted=True
                    raise



def queue_action(rec):
    """Display advisory action without altering the underlying safety decision."""
    conditional=rec.get('conditional')
    if (rec['action']=='REVIEW' and rec.get('reason_code') in ('CALLBACK_UNKNOWN','ATTEMPTS_UNKNOWN')
            and conditional and conditional.get('action') in ACTIONS):
        return conditional['action']
    return rec['action']


def rank_queue(rows):
    order={'CALL':1,'REVIEW':2,'WAIT':3,'NO_CALL':4}
    for row in rows:
        row['queue_action']=queue_action(row['rec'])
        row['check_first']=bool(row['rec'].get('conditional')) and row['rec']['action']=='REVIEW'
    def key(row):
        rec=row['rec']; task=row['task']
        value=rec['finance'].get('net_value')
        tier=0 if rec['action']=='CALL' and rec.get('reason_code')=='PROMISED_CALLBACK' else order[row['queue_action']]
        return (tier,value is None,-value if value is not None else 0,
                str(task.get('sold_out_id') or task.get('restock_task_id') or task.get('task_id') or ''),str(task.get('deal_id') or ''))
    ranked=sorted(rows,key=key)
    for i,row in enumerate(ranked,1): row['rank']=i
    return ranked


def create_app(store,password=None):
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    templates=Environment(loader=FileSystemLoader(ROOT/'templates'),autoescape=select_autoescape(['html']))
    basic=HTTPBasic(auto_error=False); csrf=secrets.token_urlsafe(32)
    def auth(cred:HTTPBasicCredentials|None=Depends(basic)):
        if password and (cred is None or not secrets.compare_digest(cred.username.encode(),b'rep') or not secrets.compare_digest(cred.password.encode(),password.encode())):
            raise HTTPException(401,'Authentication required',headers={'WWW-Authenticate':'Basic'})
    app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
    @app.middleware('http')
    async def headers(req,call_next):
        response=await call_next(req)
        response.headers['Cache-Control']='no-store'; response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response
    def render(**ctx):
        return HTMLResponse(templates.get_template('index.html').render(mode=store.mode,csrf=csrf,costs=store.costs,marks=MARKS,loaded_at=store.queue_loaded_at,**ctx))
    @app.get('/',dependencies=[Depends(auth)])
    def index(rep:str='',page:int=1,notice:str='',action:str=''):
        if action not in ACTIONS: action=''
        try: date,tasks,reps=store.queue()
        except (APIError,KeyError,ValueError,TypeError) as exc:
            LOG.warning('Queue unavailable: %s',safe_failure(exc))
            return render(error='Could not load today’s queue: '+safe_failure(exc),rows=[],reps=[],total=0,matched=0,counts={a:0 for a in ACTIONS},conditional_calls=0,date=None,page=1,pages=1,rep='',notice='',action='',actions=ACTIONS)
        # Filter using explicit task owner where available, else merchant owner.
        if rep:
            def owned(t):
                try: return (t.get('rep_id') or store.merchant(t['merchant_id']).get('rep_id'))==rep
                except (APIError,KeyError,ValueError): return False
            tasks=[t for t in tasks if owned(t)]
        # Rank the entire selected rep queue before slicing pages. Offline evidence
        # only; a page load never invokes the paid LLM. Source caches are reused.
        ranked=rank_queue(store.rows(tasks,date))
        counts={a:sum(r['queue_action']==a for r in ranked) for a in ACTIONS}
        conditional_calls=sum(r['queue_action']=='CALL' and r['check_first'] for r in ranked)
        filtered=[r for r in ranked if not action or r['queue_action']==action]
        pages=max(1,(len(filtered)+PAGE-1)//PAGE); page=min(max(1,page),pages)
        rows=filtered[(page-1)*PAGE:page*PAGE]
        return render(error=None,rows=rows,reps=reps,total=len(tasks),matched=len(filtered),counts=counts,
                      conditional_calls=conditional_calls,date=date,page=page,pages=pages,rep=rep,
                      notice=notice[:160],action=action,actions=ACTIONS)
    async def form(request):
        data=await request.body()
        if len(data)>8192: raise HTTPException(413,'Form too large')
        fields={k:v[-1] for k,v in parse_qs(data.decode(),keep_blank_values=True).items()}
        if not secrets.compare_digest(fields.get('csrf',''),csrf): raise HTTPException(403,'Invalid form token')
        return fields
    def target(fields):
        date,tasks,reps=store.queue(); mid=fields.get('merchant','')
        if not any(t.get('merchant_id')==mid for t in tasks): raise HTTPException(400,'Merchant not in current queue')
        return date,mid,reps
    def back(fields,msg):
        return RedirectResponse('/?'+urlencode({'rep':fields.get('rep',''),'page':fields.get('page','1'),'action':fields.get('action',''),'notice':msg}),303)
    @app.post('/mark',dependencies=[Depends(auth)])
    async def mark(request:Request):
        f=await form(request); _,mid,reps=await run_in_threadpool(target,f); action=f.get('mark'); reason=f.get('reason','').strip(); rep=f.get('marked_by')
        if action not in (*MARKS,'clear') or (action!='clear' and (not 1<=len(reason)<=500 or rep not in {r['rep_id'] for r in reps})):
            raise HTTPException(400,'Choose a valid mark, rep and reason (1–500 chars)')
        try: await run_in_threadpool(store.change_mark,mid,action,reason,rep)
        except APIError as e: return back(f,'Mark not saved: '+str(e))
        return back(f,'Merchant mark cleared.' if action=='clear' else 'Merchant mark saved.')
    @app.post('/analyze',dependencies=[Depends(auth)])
    async def analyze(request:Request):
        f=await form(request); date,mid,_=await run_in_threadpool(target,f)
        try: await run_in_threadpool(store.analyze,mid,date)
        except (APIError,RuntimeError,ValueError,KeyError,TypeError) as e:
            detail=safe_failure(e)
            LOG.warning('LLM analysis failed: %s',detail)
            return back(f,'LLM unavailable; retained offline evidence. '+detail)
        return back(f,'LLM evidence refreshed.')
    @app.post('/refresh',dependencies=[Depends(auth)])
    async def refresh(request:Request):
        f=await form(request)
        def clear_cache():
            with store.lock: store.cache.clear()
        await run_in_threadpool(clear_cache)
        return back(f,'Refreshed API data; LLM results retained only for unchanged evidence.')
    return app

def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--demo',action='store_true')
    g.add_argument('--live',action='store_true')
    p.add_argument('--base-url',help='Override GROUPON_BASE_URL')
    p.add_argument('--host',default='127.0.0.1')
    p.add_argument('--port',type=int,default=int(os.getenv('PORT','8000')))
    a=p.parse_args()
    password=os.getenv('DESK_PASSWORD')
    if a.host not in ('127.0.0.1','::1','localhost') and not password:
        p.error('Non-loopback access requires a separate DESK_PASSWORD; local access needs only the sandbox API key.')
    try:
        store=Store('live',Sandbox(api_key(prompt=True),base_url(a.base_url))) if a.live else Store('demo')
    except ValueError as exc:
        p.error(str(exc))
    import uvicorn
    print('Restock Desk mode:',store.mode, '| API:',store.api.base if store.api else 'none (historical fixture)')
    uvicorn.run(create_app(store,password),host=a.host,port=a.port)

if __name__=='__main__': main()
