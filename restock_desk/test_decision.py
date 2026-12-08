import unittest
from decision import recommend, automation_context
from finance import Costs

class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(merchant_id='M1', deal_id='D1', sold_out_date='2026-12-08', callback_promised='0', failed_attempts='0', do_not_contact='0')
        self.merchant = dict(merchant_id='M1', category='Health & Beauty', size_band='A', do_not_contact='0')
        self.now = '2026-12-08'
        self.model = {f'Health & Beauty|A|{r}':dict(n_worked=100,n_alone=100,gp_worked=20,gp_alone=10) for r in ('active_schedule','alert_only','neither_observed')}
        self.finding = dict(merchant_id='M1',as_of=self.now,status='insufficient_evidence',flags=[])
        self.schedule = dict(merchant_id='M1',deal_id='D1',schedule_id='S1',start_date='2026-01-01',end_date='',top_up_qty=10,cadence='weekly')
    def go(self, schedules=(), alerts=(), **kw):
        r = recommend(self.task,self.merchant,self.model,schedules,alerts,self.finding,self.now,**kw)
        self.assertFalse(r['routing_authorized']); self.assertFalse(r['eligible_for_suppression'])
        return r
    def flag(self, kind, when='2026-12-07', deal=None):
        self.finding['flags'].append(dict(type=kind,evidence=[dict(date=when,deal_id=deal,source='rep_notes',source_id='N1',quote='example')]))
    def test_positive(self): self.assertEqual(self.go()['action'],'CALL')
    def test_negative(self): self.assertEqual(self.go(costs=Costs(100,12))['action'],'NO_CALL')
    def test_dnc_beats_callback(self):
        self.merchant['do_not_contact']='1';self.task['callback_promised']='1'
        self.assertEqual(self.go()['reason_code'],'DO_NOT_CONTACT')
    def test_callback_beats_new_mark_and_pause(self):
        self.task.update(callback_promised='1',failed_attempts='3')
        self.assertEqual(self.go([self.schedule],mark={'mark':'no_call','reason':'example'})['reason_code'],'PROMISED_CALLBACK')
    def test_mark(self): self.assertEqual(self.go(mark={'mark':'no_call','reason':'confirmed'})['reason_code'],'REP_MARK')
    def test_unknown_callback(self):
        del self.task['callback_promised']; self.assertEqual(self.go(mark={'mark':'no_call','reason':'example'})['reason_code'],'CALLBACK_UNKNOWN')
    def test_pause(self):
        self.task['failed_attempts']='3';self.assertEqual(self.go()['reason_code'],'CONTACT_PAUSED')
    def test_active_schedule_not_confirmation(self): self.assertEqual(self.go([self.schedule])['reason_code'],'TOPUP_UNCONFIRMED')
    def test_confirmed_topup(self): self.assertEqual(self.go([self.schedule],max_wait_days=2,confirmed_next_topup='2026-12-09')['action'],'WAIT')
    def test_past_or_late_topup(self):
        for d in ('2026-12-07','2026-12-11'):
            self.assertEqual(self.go([self.schedule],max_wait_days=2,confirmed_next_topup=d)['action'],'REVIEW')
    def test_risk_beats_wait(self):
        self.flag('capacity_exhausted');self.assertEqual(self.go([self.schedule],max_wait_days=2,confirmed_next_topup='2026-12-09')['reason_code'],'RISK_OR_CONFLICT')
    def test_stale_future_or_other_deal_flags(self):
        self.flag('capacity_exhausted','2025-01-01');self.flag('hard_to_reach','2026-12-09');self.flag('merchant_declined',deal='OTHER')
        r=self.go();self.assertEqual(r['action'],'CALL');self.assertEqual(len(r['evidence']),1);self.assertTrue(r['evidence'][0]['historical'])
    def test_hard_to_reach(self): self.flag('hard_to_reach');self.assertEqual(self.go()['reason_code'],'ALTERNATIVE_CONTACT')
    def test_missing_automation(self): self.assertEqual(self.go(None)['action'],'REVIEW')
    def test_missing_alert(self): self.assertEqual(self.go(alerts=None)['finance']['financial_signal'],'insufficient_data')
    def test_alert_not_proof(self):
        r=self.go(alerts=[dict(merchant_id='M1',deal_id='D1',sent_date=self.now,alert_type='sold_out')]);self.assertEqual(r['finance']['automation'],'alert_only');self.assertEqual(r['action'],'CALL')
    def test_wrong_deal_or_later_alert(self):
        r=self.go([dict(self.schedule,deal_id='OTHER')], [dict(merchant_id='M1',deal_id='D1',sent_date='2026-12-09',alert_type='sold_out')]);self.assertEqual(r['finance']['automation'],'neither_observed')
    def test_detector_error(self): self.finding['status']='error';self.assertEqual(self.go()['reason_code'],'EVIDENCE_UNAVAILABLE')
    def test_sparse(self): self.model={};self.assertEqual(self.go()['reason_code'],'INSUFFICIENT_FINANCIAL_DATA')
    def test_schedule_changed(self):
        self.task['sold_out_date']='2026-12-01';self.assertEqual(self.go([dict(self.schedule,start_date='2026-12-02')])['reason_code'],'AUTOMATION_UNCERTAIN')

if __name__=='__main__': unittest.main()
