import json
import tempfile
import unittest
from pathlib import Path
from detector import canonical, prepare, detect, validate, normalize, load_files


def note(id='N1', text='The schedule tops up mondays. sorts itself.', date='2026-01-02', merchant='M1'):
    return canonical('rep_notes', {'note_id':id,'merchant_id':merchant,'created_at':date,'text':text})


class FakeGateway:
    def __init__(self, response):
        self.response = response
    def request(self, path, body):
        assert path == '/llm/v1/messages'
        assert 'thinking' not in body
        assert body['max_tokens'] == 6000
        assert body['output_config']['format']['type'] == 'json_schema'
        return self.response


class Tests(unittest.TestCase):
    def test_duplicates_future_and_other_merchant(self):
        rows = [note(), note('N2'), note('N3', date='2027-01-01'), note('N4', merchant='M2')]
        self.assertEqual(len(prepare(rows,'M1','2026-12-08')),1)
    def test_offline_unseen(self):
        r = detect([note(text='Never picks up. Would sell more now.')], 'M1','2026-12-08')
        self.assertEqual({f['type'] for f in r['flags']}, {'hard_to_reach','willing_to_restock'})
        self.assertFalse(r['routing_authorized'])
    def test_negation(self):
        r = detect([note(text='We are not fully booked.')], 'M1','2026-12-08')
        self.assertEqual(r['flags'],[])
    def test_empty(self):
        self.assertEqual(detect([], 'M1','2026-12-08')['status'],'insufficient_evidence')
    def test_repair(self):
        self.assertEqual(normalize('itâ€™s Â£20'),"it's £20")
    def test_source_specific(self):
        row = canonical('reviews', {'review_id':'R1','merchant_id':'M1','created_at':'2026-01-01','text':'No answer. Nice massage.'})
        self.assertEqual(detect([row],'M1','2026-12-08')['flags'],[])
    def test_conflict(self):
        r=detect([note(),note('N2','Monthly top-up.')],'M1','2026-12-08')
        self.assertIn('conflicting_evidence',{f['type'] for f in r['flags']})
    def test_fabricated_quote(self):
        rows=[note()]
        flags, rejected = validate({'flags':[{'type':'self_restocking','evidence':[{'source':'rep_notes','source_id':'N1','quote':'made up'}]}]},rows)
        self.assertEqual((flags,rejected),([],1))
    def test_unknown_source_id(self):
        flags, rejected = validate({'flags':[{'type':'self_restocking','evidence':[{'source':'rep_notes','source_id':'bad','quote':'sorts itself'}]}]},[note()])
        self.assertEqual((flags,rejected),([],1))
    def test_online_mock(self):
        payload = {'flags':[{'type':'self_restocking','evidence':[{'source':'rep_notes','source_id':'N1','quote':'sorts itself'}]}]}
        gw=FakeGateway({'stop_reason':'end_turn','content':[{'type':'text','text':json.dumps(payload)}]})
        r=detect([note()],'M1','2026-12-08','online',gw)
        self.assertEqual(r['flags'][0]['evidence'][0]['date'],'2026-01-02')
        self.assertFalse(r['routing_authorized'])
    def test_truncated_response(self):
        with self.assertRaises(RuntimeError):
            detect([note()],'M1','2026-12-08','online',FakeGateway({'stop_reason':'max_tokens'}))
    def test_single_csv(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'unseen.csv'; p.write_text('note_id,merchant_id,created_at,text\nN1,M1,2026-01-02,no answer\n')
            self.assertEqual(load_files(p)[0]['source'],'rep_notes')

if __name__ == '__main__': unittest.main()
