import re, unittest
from fastapi.testclient import TestClient
from app import Store,create_app,team_day,soldout_day,rank_queue,queue_action
from api_client import Sandbox,APIError

class FakeAPI:
    def __init__(self,d): self.d=d; self.marks={}; self.calls=[]
    def request(self,path,body=None):
        self.calls.append(path)
        if path=='/me': return {'team_time':self.d['as_of']+'T09:00:00Z'}
        if path.startswith('/merchants/'):
            mid=path.split('/')[-1]; return dict(next(m for m in self.d['merchants'] if m['merchant_id']==mid),mark=self.marks.get(mid))
        if path=='/llm/v1/messages': return {'stop_reason':'end_turn','content':[{'type':'text','text':'{"flags":[]}'}]}
        raise APIError('Unexpected endpoint')
    def pages(self,path,**query):
        self.calls.append(path)
        key={'/soldouts/today':'tasks','/reps':'reps','/automation/schedules':'schedules','/automation/alerts':'alerts'}[path]
        return [r for r in self.d[key] if not query.get('merchant_id') or r['merchant_id']==query['merchant_id']]
    def merchant_rows(self,mid): return [r for r in self.d['text'] if r['merchant_id']==mid]
    def mark(self,mid,mark,reason,rep): self.marks[mid]={'mark':mark,'reason':reason,'marked_by':rep}
    def unmark(self,mid): self.marks.pop(mid,None)

class AppTests(unittest.TestCase):
    def setUp(self):
        self.store=Store('demo'); self.client=TestClient(create_app(self.store)); self.mid=self.store.demo['tasks'][0]['merchant_id']; self.rep=self.store.demo['reps'][0]['rep_id']
    def token(self,c=None): return re.search(r'name="csrf" value="([^"]+)"',(c or self.client).get('/').text).group(1)
    def test_demo_pages(self):
        r=self.client.get('/'); self.assertEqual(r.status_code,200); self.assertIn('Historical demo',r.text); self.assertIn('Priority #1',r.text); self.assertIn('Page 1 of 5',r.text); self.assertIn('Page 2 of 5',self.client.get('/?page=2').text)
    def test_queue_rank_precedes_pagination(self):
        date,tasks,_=self.store.queue()
        rows=rank_queue(self.store.rows(tasks,date))
        expected=[r['task']['deal_id'] for r in rows]
        actual=[]
        for page in range(1,6):
            html=self.client.get(f'/?page={page}').text
            actual.extend(re.findall(r'<article data-deal-id="([^"]+)"',html))
        self.assertEqual(actual,expected)
        self.assertEqual(len(set(actual)),36)
        self.assertNotEqual(actual,[t['deal_id'] for t in tasks])
        self.assertTrue(all(r['rec']['reason_code']=='PROMISED_CALLBACK' for r in rows[:3]))
        self.assertEqual([r['rec']['finance']['net_value'] for r in rows[3:10]],sorted([r['rec']['finance']['net_value'] for r in rows[3:10]],reverse=True))
    def test_action_and_rep_filters_and_redirect(self):
        rep=self.store.merchant(self.mid)['rep_id']
        date,tasks,_=self.store.queue()
        ranked=rank_queue(self.store.rows([t for t in tasks if self.store.merchant(t['merchant_id'])['rep_id']==rep],date))
        expected=[r['task']['deal_id'] for r in ranked if r['queue_action']=='NO_CALL']
        html=self.client.get('/',params={'rep':rep,'action':'NO_CALL'}).text
        self.assertEqual(re.findall(r'<article data-deal-id="([^"]+)"',html),expected[:8])
        self.assertIn('No call (',html)
        res=self.client.post('/refresh',data={'csrf':self.token(),'rep':rep,'action':'NO_CALL'},follow_redirects=False)
        self.assertEqual(res.status_code,303); self.assertIn('action=NO_CALL',res.headers['location']); self.assertIn('rep='+rep,res.headers['location'])
    def test_live_conditional_call_is_visible_and_filterable(self):
        fake=FakeAPI(self.store.demo)
        for t in fake.d['tasks']:
            t.pop('callback_promised',None); t.pop('failed_attempts',None)
        store=Store('live',fake); date,tasks,_=store.queue(); rows=rank_queue(store.rows(tasks,date))
        calls=[r for r in rows if r['queue_action']=='CALL']
        self.assertTrue(calls); self.assertTrue(all(r['rec']['action']=='REVIEW' and r['check_first'] and not r['rec']['routing_authorized'] for r in calls))
        c=TestClient(create_app(store)); html=c.get('/?action=CALL').text
        self.assertIn('CALL · CHECK FIRST',html); self.assertIn('Conditional advice: CALL',html)
        self.assertEqual(re.findall(r'<article data-deal-id="([^"]+)"',html),[r['task']['deal_id'] for r in calls[:8]])
        self.assertNotIn('/llm/v1/messages',fake.calls)
    def test_rank_safety_and_unknown_values(self):
        def row(id,action,value,code='',conditional=None):
            return {'task':{'deal_id':id},'rec':{'action':action,'finance':{'net_value':value},'reason_code':code,'conditional':conditional,'routing_authorized':False}}
        rows=[row('dnc','NO_CALL',100,'DO_NOT_CONTACT'),row('risk','REVIEW',50,'RISK_OR_CONFLICT'),row('unknown','REVIEW',None),row('call','CALL',4),row('callback','CALL',-10,'PROMISED_CALLBACK'),row('conditional','REVIEW',8,'CALLBACK_UNKNOWN',{'action':'CALL'}),row('wait','WAIT',-3),row('negative','REVIEW',-2,'ATTEMPTS_UNKNOWN',{'action':'NO_CALL'})]
        ranked=rank_queue(rows)
        self.assertEqual([r['task']['deal_id'] for r in ranked],['callback','conditional','call','risk','unknown','wait','dnc','negative'])
        self.assertEqual(ranked[1]['rec']['action'],'REVIEW')
        self.assertEqual(ranked[-1]['rec']['action'],'REVIEW')
        self.assertTrue(all(not r['rec']['routing_authorized'] for r in ranked))
    def test_demo_dates_and_all_queue_rows(self):
        date,tasks,reps=self.store.queue()
        self.assertEqual(date,max(t['sold_out_date'] for t in tasks))
        rows=self.store.rows(tasks,date)
        self.assertEqual(len(rows),36)
        self.assertFalse(any(r['rec']['reason_code']=='DATA_UNAVAILABLE' for r in rows))
    def test_mark_clear_and_escape(self):
        data={'csrf':self.token(),'merchant':self.mid,'mark':'no_call','reason':'<script>test</script>','marked_by':self.rep}
        r=self.client.post('/mark',data={**data,'rep':self.store.merchant(self.mid)['rep_id'],'action':'NO_CALL'}); self.assertEqual(r.status_code,200); self.assertIn('&lt;script&gt;',r.text); self.assertNotIn('<script>test</script>',r.text); self.assertIn(self.mid,self.store.marks)
        self.client.post('/mark',data={**data,'mark':'clear'}); self.assertNotIn(self.mid,self.store.marks)
    def test_invalid_mark_and_csrf(self):
        self.assertEqual(self.client.post('/mark',data={}).status_code,403)
        self.assertEqual(self.client.post('/mark',data={'csrf':self.token(),'merchant':self.mid,'mark':'bad'}).status_code,400)
    def test_demo_does_not_spend(self):
        r=self.client.post('/analyze',data={'csrf':self.token(),'merchant':self.mid}); self.assertIn('LLM unavailable',r.text); self.assertEqual(self.store.online,{})
    def test_live_flow_mock(self):
        fake=FakeAPI(self.store.demo); s=Store('live',fake); app=create_app(s,'secret'); self.assertEqual(TestClient(app).get('/').status_code,401)
        c=TestClient(app,headers={'Authorization':'Basic cmVwOnNlY3JldA=='}); token=self.token(c); self.assertIn('Live sandbox',c.get('/').text)
        data={'csrf':token,'merchant':self.mid,'mark':'no_call','reason':'confirmed','marked_by':self.rep}
        self.assertIn('Merchant mark saved',c.post('/mark',data=data).text); self.assertIn(self.mid,fake.marks)
        self.assertIn('LLM evidence refreshed',c.post('/analyze',data=data).text)
        c.post('/analyze',data=data); self.assertEqual(fake.calls.count('/llm/v1/messages'),1)
        self.assertFalse(any('/routing/switch' in x for x in fake.calls))
    def test_refresh_reads_live_queue_again(self):
        fake=FakeAPI(self.store.demo); store=Store('live',fake); c=TestClient(create_app(store)); token=self.token(c)
        self.assertIn('Live queue fetched at',c.get('/').text)
        self.assertEqual(fake.calls.count('/soldouts/today'),1)
        fake.d['tasks']=fake.d['tasks'][:1]
        response=c.post('/refresh',data={'csrf':token})
        self.assertEqual(fake.calls.count('/soldouts/today'),2)
        self.assertIn('Page 1 of 1',response.text)
    def test_changed_evidence_invalidates_llm_cache(self):
        fake=FakeAPI(self.store.demo); store=Store('live',fake); c=TestClient(create_app(store)); token=self.token(c)
        data={'csrf':token,'merchant':self.mid}
        self.assertIn('LLM evidence refreshed',c.post('/analyze',data=data).text)
        self.assertEqual(fake.calls.count('/llm/v1/messages'),1)
        fake.d['text'].append({'merchant_id':self.mid,'source':'rep_notes','source_id':'NEW','date':fake.d['as_of'],'text':'New note','deal_id':None,'rep_id':None})
        c.post('/refresh',data={'csrf':token})
        self.assertNotIn((fake.d['as_of'],self.mid),store.online)
        c.post('/analyze',data=data)
        self.assertEqual(fake.calls.count('/llm/v1/messages'),2)
    def test_llm_failure_visible(self):
        class Failing(FakeAPI):
            def request(self,path,body=None):
                if path=='/llm/v1/messages': raise APIError('HTTP 503 at /llm/v1/messages (upstream_unavailable)')
                return super().request(path,body)
        c=TestClient(create_app(Store('live',Failing(self.store.demo))))
        r=c.post('/analyze',data={'csrf':self.token(c),'merchant':self.mid})
        self.assertIn('HTTP 503',r.text); self.assertIn('upstream_unavailable',r.text)
    def test_missing_fields_review(self):
        t=dict(self.store.demo['tasks'][0]); del t['callback_promised']; self.assertEqual(self.store.rows([t],self.store.demo['as_of'])[0]['rec']['reason_code'],'CALLBACK_UNKNOWN')
    def test_observed_live_timestamp_and_missing_routing_fields(self):
        fake=FakeAPI(self.store.demo)
        for task in fake.d['tasks']:
            task['sold_out_at']=task.pop('sold_out_date')+'T08:30:00Z'
            task.pop('callback_promised',None); task.pop('failed_attempts',None)
        store=Store('live',fake); date,tasks,_=store.queue(); rows=store.rows(tasks,date)
        self.assertEqual(len(rows),36)
        self.assertFalse(any(r['rec']['reason_code']=='DATA_UNAVAILABLE' for r in rows))
        self.assertTrue(all(r['task']['sold_out_date'] for r in rows))
        candidates=[r['rec'] for r in rows if r['rec']['reason_code']=='CALLBACK_UNKNOWN']
        self.assertTrue(candidates)
        self.assertTrue(all(r['action']=='REVIEW' and not r['routing_authorized'] and r['conditional']['requires']==['no promised callback','fewer than three failed attempts'] for r in candidates))
        self.assertTrue(any(r['conditional']['action']=='CALL' for r in candidates))
        self.assertTrue(any(r['conditional']['action']=='NO_CALL' for r in candidates))
        c=TestClient(create_app(store)); self.assertIn('Conditional advice:',c.get('/').text)
    def test_live_display_clock_uses_team_day_and_money(self):
        fake=FakeAPI(self.store.demo)
        for task in fake.d['tasks']:
            task.pop('sold_out_date',None)
            task['sold_out_at']='Tuesday 09:12'
            task.pop('callback_promised',None); task.pop('failed_attempts',None)
        store=Store('live',fake); date,tasks,_=store.queue(); rows=store.rows(tasks,date)
        self.assertTrue(all(t['sold_out_date']==date and t['sold_out_date_source']=='today_endpoint_team_date' for t in tasks))
        self.assertFalse(any(r['rec']['reason_code']=='DATA_UNAVAILABLE' for r in rows))
        self.assertTrue(all(r['rec']['finance']['net_value'] is not None for r in rows))
        self.assertTrue(all(not r['rec']['routing_authorized'] for r in rows))
        html=TestClient(create_app(store)).get('/').text
        self.assertIn('Estimated net value',html); self.assertIn('(team day)',html)
    def test_invalid_or_conflicting_explicit_date_not_overwritten(self):
        from app import normalize_task
        for task in ({'sold_out_at':'2026-99-99T09:00:00Z'}, {'sold_out_date':'invalid','sold_out_at':'09:00'}, {'sold_out_date':'2026-11-09','sold_out_at':'2026-11-10T09:00:00Z'}):
            self.assertIsNone(normalize_task(task,'2026-11-10')['sold_out_date'])
    def test_evidence_failure_keeps_finance(self):
        class NoText(FakeAPI):
            def merchant_rows(self,mid): raise APIError('Text endpoint unavailable')
        fake=NoText(self.store.demo); store=Store('live',fake)
        date,tasks,_=store.queue(); rows=store.rows(tasks[:1],date)
        rec=rows[0]['rec']
        self.assertIsNotNone(rec['finance']['net_value'])
        self.assertEqual(rec['detector_mode'],'unavailable')
        self.assertFalse(rec['routing_authorized'])
    def test_automation_source_failure_does_not_invent_regime(self):
        class NoSchedules(FakeAPI):
            def pages(self,path,**query):
                if path=='/automation/schedules': raise APIError('Schedule endpoint unavailable')
                return super().pages(path,**query)
        store=Store('live',NoSchedules(self.store.demo)); date,tasks,_=store.queue()
        rec=store.rows(tasks[:1],date)[0]['rec']
        self.assertEqual(rec['automation']['regime'],'unknown')
        self.assertIsNone(rec['finance']['net_value'])
        self.assertFalse(rec['routing_authorized'])
    def test_timestamp_normalization(self):
        self.assertEqual(soldout_day({'sold_out_at':'2026-11-10T09:00:00Z'}),'2026-11-10')
        self.assertEqual(team_day({},[{'sold_out_at':'2026-11-10T09:00:00Z'}]),'2026-11-10')
        self.assertIsNone(soldout_day({'sold_out_at':'2026-11-10','sold_out_date':'2026-11-09'}))
        self.assertIsNone(soldout_day({}))
    def test_team_date(self):
        self.assertEqual(team_day({'team_time':'2026-11-09T09:00:00Z'},[]),'2026-11-09')
        with self.assertRaises(APIError): team_day({},[])
    def test_pagination(self):
        s=Sandbox('test'); responses=iter([{'data':[1],'next_cursor':'next'},{'data':[2],'next_cursor':None}]); paths=[]
        def request(path): paths.append(path); return next(responses)
        s.request=request; self.assertEqual(s.pages('/notes',merchant_id='M1'),[1,2]); self.assertIn('cursor=next',paths[1])
    def test_repeated_cursor(self):
        s=Sandbox('test'); s.request=lambda path:{'data':[],'next_cursor':'same'}
        with self.assertRaises(APIError): s.pages('/notes')
if __name__=='__main__': unittest.main()
