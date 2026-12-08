import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from routing import plan
from routing.suppressions import COLUMNS

ROOT = Path(__file__).resolve().parent.parent
ROWS = plan.load_rows(ROOT / 'input/todays_soldouts.csv')
HEADER = ','.join(COLUMNS) + '\n'


class SuppressionPatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / 's.csv'
        self.cfg = {**plan.load_config(), 'suppression_file': str(self.file)}
        self.priors = plan.load_priors()
        self.baseline = plan.build_plan(ROWS, self.priors, self.cfg)
        self.by_id = {r['task_id']: r for r in ROWS}
        self.eligible = [self.by_id[r['task_id']] for r in sum(self.baseline, []) if r['reason'] == 'restock']
        self.callbacks = [self.by_id[r['task_id']] for r in sum(self.baseline, []) if r['reason'] == 'callback']

    def run_plan(self, on=True):
        return plan.build_plan(ROWS, self.priors, {**self.cfg, 'suppress_soldout_tasks': on})

    def write(self, *rows):
        self.file.write_text(HEADER + ''.join(','.join(r) + '\n' for r in rows))

    def entry(self, deal='', merchant=''):
        return (deal, merchant, 'approved test', 'merchant_ops', '2026-11-01')

    def assert_filtered(self, predicate):
        remaining = [r for r in ROWS if r['callback_promised'] != '0' or not predicate(r)]
        self.assertEqual(self.run_plan(), plan.build_plan(remaining, self.priors, self.cfg))

    def test_original_full_plan_snapshot(self):
        expected = json.loads((ROOT / "tests/fixtures/original_plan.json").read_text())
        self.assertEqual(list(self.run_plan(False)), expected)

    def test_disabled_does_not_read_file(self):
        self.file.write_text('broken')
        with patch.object(plan, 'load_suppressions', side_effect=AssertionError('must not read')):
            self.assertEqual(self.run_plan(False), self.baseline)

    def test_deal_only(self):
        deal = self.eligible[0]['deal_id']
        self.write(self.entry(deal=deal))
        self.assert_filtered(lambda r: r['deal_id'] == deal)

    def test_merchant_only(self):
        merchant = self.eligible[0]['merchant_id']
        self.write(self.entry(merchant=merchant))
        self.assert_filtered(lambda r: r['merchant_id'] == merchant)

    def test_both_ids(self):
        r = self.eligible[0]
        self.write(self.entry(r['deal_id'], r['merchant_id']))
        self.assert_filtered(lambda x: x['deal_id'] == r['deal_id'] and x['merchant_id'] == r['merchant_id'])
        self.write(self.entry(r['deal_id'], 'unmatched-merchant'))
        self.assertEqual(self.run_plan(), self.baseline)

    def test_callback_protected(self):
        self.write(*(self.entry(merchant=r['merchant_id']) for r in self.callbacks))
        ids = {x['task_id'] for x in sum(self.run_plan(), [])}
        self.assertTrue(all(r['task_id'] in ids for r in self.callbacks))

    def test_missing_and_header_only(self):
        self.assertEqual(self.run_plan(), self.baseline)
        self.write()
        self.assertEqual(self.run_plan(), self.baseline)

    def test_invalid_file_is_atomic(self):
        valid = ','.join(self.entry(deal=self.eligible[0]['deal_id'])) + '\n'
        for invalid in ['broken', HEADER + valid + ',,reason,ops,2026-11-01\n',
                        HEADER + valid + 'D1,,reason,ops,bad-date\n',
                        HEADER + valid + 'D1,,reason,ops,2026-11-01,extra\n',
                        HEADER + valid + 'D1,,reason,ops\n',
                        HEADER + valid + 'D1,,,ops,2026-11-01\n',
                        HEADER + valid + '"unterminated']:
            with self.subTest(invalid=invalid):
                self.file.write_text(invalid)
                with self.assertLogs(plan.LOG, 'ERROR'):
                    self.assertEqual(self.run_plan(), self.baseline)

    def test_unreadable_file(self):
        with patch.object(plan, 'load_suppressions', side_effect=PermissionError('denied')):
            with self.assertLogs(plan.LOG, 'ERROR'):
                self.assertEqual(self.run_plan(), self.baseline)

    def test_rollback_and_audit(self):
        self.write(self.entry(deal=self.eligible[0]['deal_id']))
        with self.assertLogs(plan.LOG, 'INFO') as logs:
            self.assertNotEqual(self.run_plan(), self.baseline)
        self.assertIn(self.eligible[0]['task_id'], '\n'.join(logs.output))
        self.assertEqual(self.run_plan(False), self.baseline)

    def test_unknown_flag_not_enabled(self):
        self.write(self.entry(deal=self.eligible[0]['deal_id']))
        self.assertEqual(self.run_plan('true'), self.baseline)

    def test_override_precedence(self):
        root = Path(self.tmp.name)
        (root / 'config').mkdir()
        (root / 'config/routing.json').write_text(json.dumps({**self.cfg, 'suppress_soldout_tasks': True}))
        override = root / 'config/env_overrides.json'
        self.write(self.entry(deal=self.eligible[0]['deal_id']))
        with patch.object(plan, 'ROOT', root):
            override.write_text(json.dumps({'routing': {'suppress_soldout_tasks': False}}))
            self.assertEqual(plan.build_plan(ROWS, self.priors), self.baseline)
            (root / 'config/routing.json').write_text(json.dumps({**self.cfg, 'suppress_soldout_tasks': False}))
            override.write_text(json.dumps({'routing': {'suppress_soldout_tasks': True}}))
            self.assertNotEqual(plan.build_plan(ROWS, self.priors), self.baseline)

    def test_legacy_restrictions_preserved(self):
        self.write(self.entry(deal=self.eligible[0]['deal_id']))
        for item in sum(self.run_plan(), []):
            r = self.by_id[item['task_id']]
            self.assertEqual(r['do_not_contact'], '0')
            self.assertNotIn(r['deal_id'], self.cfg['suppressed_deal_ids'])
            if r['callback_promised'] == '0':
                self.assertLess(int(r['failed_attempts']), self.cfg['max_failed_attempts'])

    def test_relative_path_resolves_against_service_root(self):
        self.write(self.entry(deal=self.eligible[0]['deal_id']))
        with patch.object(plan, 'ROOT', Path(self.tmp.name)):
            cfg = {**self.cfg, 'suppression_file': 's.csv', 'suppress_soldout_tasks': True}
            self.assertEqual(plan.build_plan(ROWS, self.priors, cfg), self.run_plan())


if __name__ == '__main__':
    unittest.main()
