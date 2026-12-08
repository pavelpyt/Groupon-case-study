import unittest
from datetime import date
from holdout import assign, readout

class TestHoldout(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(merchant_id=f'M{i}',deal_id=f'D{i}',sold_out_id=f'S{i}',sold_out_date='2026-01-08') for i in range(40)]
        self.cohort=assign(self.rows,'pilot-1')
        self.out=[dict(r,gp_30d_after_gbp='20',rep_minutes='0' if r['arm']=='treatment' else '12') for r in self.cohort]
    def test_assignment(self):
        self.assertEqual(self.cohort,assign(self.rows[::-1],'pilot-1'))
        self.assertEqual(len(assign(self.rows+[dict(self.rows[0],sold_out_id='late',sold_out_date='2026-01-09')],'pilot-1')),40)
        self.assertEqual({r['arm'] for r in self.cohort},{'control','treatment'})
    def test_readout(self):
        r=readout(self.cohort,self.out,date(2026,2,7),30)
        self.assertEqual(r['status'],'complete'); self.assertEqual(r['incremental_gp_per_merchant'],0); self.assertEqual(r['net_capacity_adjusted_per_merchant'],6)
    def test_pending(self):
        for rows,day in [(self.out[:-1],date(2026,2,7)),(self.out,date(2026,2,6))]:
            r=readout(self.cohort,rows,day,30); self.assertEqual(r['status'],'pending'); self.assertNotIn('incremental_gp_per_merchant',r)
    def test_mismatch(self):
        bad=[dict(x) for x in self.out]; bad[0]['merchant_id']='wrong'
        with self.assertRaises(ValueError): readout(self.cohort,bad,date(2026,2,7),30)
