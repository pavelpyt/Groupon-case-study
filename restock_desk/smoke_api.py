"""Read-only contract check. Prints field names, counts and team clock fields; never keys or merchant text."""
import os, argparse
from connection import api_key
from api_client import Sandbox
from app import team_day, unwrap, soldout_day, normalize_task, safe_failure
from detector import detect
from api_client import APIError

def describe(label, value):
    if isinstance(value,dict): print(label, 'fields:', ', '.join(sorted(value)))
    elif isinstance(value,list): print(label, 'rows:', len(value), 'first-row fields:', ', '.join(sorted(value[0])) if value and isinstance(value[0],dict) else '-')

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--base-url'); p.add_argument('--llm',action='store_true',help='Optional single paid LLM check using first merchant with evidence'); args=p.parse_args()
    try: api=Sandbox(api_key(prompt=True),args.base_url)
    except ValueError as exc: p.error(str(exc))
    me=unwrap(api.request('/me')); describe('/me',me)
    tasks=api.pages('/soldouts/today'); describe('/soldouts/today',tasks)
    date=team_day(me,tasks,os.getenv('GROUPON_TEAM_DATE'))
    print('Team date:',date)
    print('Sold-out dates:',sorted({normalize_task(t,date)['sold_out_date'] or 'unknown' for t in tasks}))
    if tasks:
        print('First-row clock fields:', {k:str(tasks[0].get(k))[:100] for k in ('sold_out_at','team_time','world_day')})
        print('Date provenance:',sorted({normalize_task(t,date)['sold_out_date_source'] for t in tasks}))
    if tasks:
        m=tasks[0]['merchant_id']; describe('/merchants/{id}',unwrap(api.request('/merchants/'+m)))
        for path in ('/automation/schedules','/automation/alerts','/notes','/alert-replies','/reviews','/refunds'):
            describe(path,api.pages(path,merchant_id=m))
        print('Task callback / failed-attempt fields present:', all('callback_promised' in x and 'failed_attempts' in x for x in tasks))
    if args.llm:
        for mid in dict.fromkeys(t['merchant_id'] for t in tasks):
            rows=api.merchant_rows(mid)
            if not any(r['date'][:10]<=date and r['text'].strip() for r in rows): continue
            try:
                result=detect(rows,mid,date,mode='online',gateway=api)
            except (APIError,RuntimeError,ValueError,TypeError,KeyError) as exc:
                print('LLM check FAILED:',safe_failure(exc)); raise SystemExit(1) from None
            print('LLM check OK:',result['records_analyzed'],'records;',len(result['flags']),'flags;',result['rejected_evidence'],'rejected citations')
            break
        else: print('LLM check skipped: no eligible merchant evidence.')
    print('No API writes.' + (' LLM check requested.' if args.llm else ' No LLM spend.'))
if __name__=='__main__': main()
