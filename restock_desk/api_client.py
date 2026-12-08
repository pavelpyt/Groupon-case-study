"""Small server-side sandbox client. No routing writes are implemented."""
import json, logging, threading, time, urllib.error, urllib.parse, urllib.request
from detector import SOURCES, canonical
from connection import api_key, base_url

class APIError(RuntimeError):
    pass

LOG = logging.getLogger("uvicorn.error")

def http_error_detail(error):
    # Never print arbitrary upstream bodies: they may echo merchant text or credentials.
    try:
        body = json.loads(error.read(16384))
        item = body.get('error', body)
        if not isinstance(item, dict): return ''
        kind = item.get('type') or item.get('code')
        allowed = {'invalid_request_error','authentication_error','permission_error','not_found_error',
                   'rate_limit_error','overloaded_error','upstream_unavailable','budget_exceeded','api_error'}
        msg = str(item.get('message','')).lower()
        hint = next((name for needle,name in [('output_config','output_config rejected'),('json_schema','JSON schema rejected'),
                  ('thinking','thinking parameter rejected'),('max_tokens','max_tokens rejected'),
                  ('model','model parameter rejected'),('api key','API credential rejected')] if needle in msg), '')
        return '; '.join(x for x in (kind if isinstance(kind,str) and kind in allowed else '',hint) if x)
    except (ValueError,TypeError,AttributeError,OSError):
        return ''


class Sandbox:
    def __init__(self, key=None, base=None):
        self.key, self.base, self.lock, self.last = api_key(key), base_url(base), threading.Lock(), 0.0

    def request(self, path, body=None, *, method=None):
        method = method or ('POST' if body is not None else 'GET')
        for attempt in range(3 if method in ('GET','POST') else 1):
            with self.lock:
                time.sleep(max(0, .13-(time.monotonic()-self.last)))
                self.last = time.monotonic()
                req = urllib.request.Request(self.base+path, method=method,
                    data=None if body is None else json.dumps(body).encode(), headers={
                    'Authorization':'Bearer '+self.key, 'Content-Type':'application/json',
                    'anthropic-version':'2023-06-01', 'Cache-Control':'no-cache'})
                try:
                    with urllib.request.urlopen(req,timeout=25) as res:
                        raw = res.read()
                        result = json.loads(raw) if raw else {}
                        LOG.info('Sandbox %s %s -> %s', method, path.split('?')[0], getattr(res,'status',200))
                        return result
                except urllib.error.HTTPError as e:
                    code = e.code
                    detail = http_error_detail(e)
                    message = f'HTTP {code} at {path.split("?")[0]}' + (f' ({detail})' if detail else '')
                    LOG.warning('Sandbox %s %s', method, message)
                    if code not in (429,503) or attempt==2 or method not in ('GET','POST'):
                        raise APIError(message) from None
                    try: delay=max(1,float(e.headers.get('Retry-After',1)))
                    except ValueError: delay=1
                    if delay>15: raise APIError('API asks for a longer retry; retry manually later') from None
                except (OSError,ValueError) as e:
                    raise APIError(f'Invalid or unavailable response at {path.split("?")[0]}') from None
            time.sleep(delay)
        raise APIError('Retries exhausted')

    def pages(self,path,**query):
        cursor=None; seen=set(); rows=[]
        for _ in range(200):
            args={'limit':1000,**query}
            if cursor is not None: args['cursor']=cursor
            page=self.request(path+'?'+urllib.parse.urlencode(args))
            if not isinstance(page,dict) or not isinstance(page.get('data'),list) or 'next_cursor' not in page:
                raise APIError(f'Unexpected pagination contract at {path}')
            rows.extend(page['data']); cursor=page['next_cursor']
            if cursor is None: return rows
            if not isinstance(cursor,str) or cursor in seen: raise APIError('Invalid/repeated cursor')
            seen.add(cursor)
        raise APIError('Pagination safety limit exceeded')

    def merchant_rows(self,merchant):
        return [canonical(source,r) for source,(_,endpoint,*_) in SOURCES.items()
                for r in self.pages('/'+endpoint,merchant_id=merchant) if r.get('merchant_id')==merchant]

    def mark(self,merchant,mark,reason,rep):
        return self.request('/merchants/'+urllib.parse.quote(merchant,safe='')+'/mark',
             {'mark':mark,'reason':reason,'marked_by':rep},method='PUT')

    def unmark(self,merchant):
        return self.request('/merchants/'+urllib.parse.quote(merchant,safe='')+'/mark',method='DELETE')
