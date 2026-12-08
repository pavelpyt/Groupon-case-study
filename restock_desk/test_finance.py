import tempfile
import unittest
from pathlib import Path
from finance import Costs, evaluate, fit


class FinanceTests(unittest.TestCase):
    def setUp(self):
        self.key = 'Health & Beauty|A|alert_only'
        self.stats = dict(n_worked=60, n_alone=50, gp_worked=24, gp_alone=10)
        self.model = {self.key: self.stats}

    def score(self, costs=Costs(), model=None, regime='alert_only'):
        return evaluate(self.model if model is None else model, 'Health & Beauty', 'A', regime, costs)

    def test_net_value(self):
        r = self.score(Costs(30, 12, 2))
        self.assertEqual(r['net_value'], 6)
        self.assertEqual(r['rep_cost'], 6)
        self.assertEqual(r['financial_signal'], 'positive')
        self.assertFalse(r['routing_authorized'])

    def test_negative_and_break_even(self):
        self.assertEqual(self.score(Costs(30, 12, 8))['financial_signal'], 'non_positive')
        self.assertEqual(self.score(Costs(30, 12, 9))['net_value'], -1)

    def test_sparse_fallback(self):
        model = {self.key: {**self.stats, 'n_worked': 29}, '*|A|alert_only': self.stats}
        self.assertEqual(self.score(model=model)['segment'], '*|A|alert_only')

    def test_sparse_abstains(self):
        self.assertIsNone(self.score(model={self.key: {**self.stats, 'n_alone': 29}})['net_value'])

    def test_no_cross_automation_fallback(self):
        self.assertIsNone(self.score(regime='active_schedule')['net_value'])
        self.assertIsNone(self.score(regime=None)['net_value'])

    def test_invalid_costs(self):
        for x in (-1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                Costs(x)

    def test_fit_includes_failed_attempts_and_skips_missing_gp(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'events.csv'
            p.write_text('sold_out_id,gp_30d_after_gbp,automation,size_band,category,worked\n'
                         '1,20,alert_only,A,Health & Beauty,True\n'
                         '2,0,alert_only,A,Health & Beauty,True\n'
                         '3,5,alert_only,A,Health & Beauty,False\n'
                         '4,,alert_only,A,Health & Beauty,False\n')
            s = fit(p)[self.key]
            self.assertEqual(s['gp_worked'], 10)
            self.assertEqual(s['n_worked'], 2)
            self.assertEqual(s['n_alone'], 1)
            p.write_text(p.read_text()+'1,1,alert_only,A,Health & Beauty,True\n')
            with self.assertRaises(ValueError):
                fit(p)


if __name__ == '__main__':
    unittest.main()
