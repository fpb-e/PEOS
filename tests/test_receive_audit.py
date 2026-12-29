import sys, unittest, tempfile, os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from peos_receive_audit import summarize, append, audit_files

ref = dict(mode='GENERAL',cid='test-chat',event='a')
ok = dict(ref,stage='sync',seq=8,ack=True,writes=1,stored='0'*64,readback='0'*64,
          input_sha256='1'*64,received_sha256='1'*64,roles=['MELCHIOR','BALTHASAR','CASPER'])
begin = dict(ref,stage='receive')
answer = dict(ref, stage='response')
permission = dict(ref, stage='permission')
trial = dict(ref, after_restart=True, selection='model')


class TestMeasures(unittest.TestCase):
    def table(self, *events):
        return summarize([dict(ref,after_restart=True)],events)['groups']['GENERAL']['restart']

    def test_missed_and_late(self):
        for events in [[],[ok],[dict(ref,stage='backfill'),begin,ok],[dict(begin,replay=True),ok]]:
            x=self.table(*events)
            self.assertEqual((x['expected'],x['called'],x['synced'],x['sync_per_call']),(1,0,0,None))

    def test_error_counts_only_attempt(self):
        for fail in [dict(ok,stage='error'),dict(ok,readback='1'*64),dict(ok,ack=1),
                     dict(ok,writes=2),dict(ok,stored='',readback='')]:
            x=self.table(begin,fail,begin,ok)
            self.assertEqual((x['called_rate'],x['synced_rate'],x['handoff_rate']),(1.,0.,0.))

    def test_independent_coverage(self):
        plan=[dict(ref,event=k,after_restart=(k!='a')) for k in 'abcd']
        data=[begin,ok,dict(begin,event='b'),dict(ok,event='b',seq=9,roles=[]),
              dict(begin,event='c'),dict(ok,event='c',ack=False,seq=10)]
        a=summarize(plan,data)['groups']['GENERAL']
        self.assertEqual(a['normal']['handoff'],1)
        self.assertEqual([a['restart'][n] for n in ['expected','called','synced','handoff']],[3,2,1,0])

    def test_replay(self):
        a=self.table(begin,ok,begin,dict(ref,stage='duplicate',writes=0,seq=8))
        self.assertEqual((a['expected'],a['called'],a['replays'],a['duplicate_writes']),(1,1,1,0))
        self.assertEqual(self.table(begin,ok,ok)['duplicate_writes'],1)
        self.assertEqual(self.table(begin,ok,dict(ref,stage='duplicate',writes=2))['unverified_replays'],1)
        self.assertEqual(self.table(begin,ok,dict(ref,stage='duplicate',writes=0,seq=5))['unverified_replays'],1)

    def test_distinct_input_and_event_ids(self):
        with self.assertRaises(ValueError):self.table(dict(begin,cid='other'))
        plan=[dict(ref,after_restart=False)]
        with self.assertRaises(ValueError):summarize(plan*2,[])
        r=summarize(plan+[dict(plan[0],event='b')],[begin,ok,dict(begin,event='b'),dict(ok,event='b')])
        self.assertEqual(len(r['exceptions']),2)
        with tempfile.TemporaryDirectory() as tmp:
            a,b=Path(tmp)/'plan',Path(tmp)/'trace'
            append(a,plan[0])
            append(b,begin)
            append(b,ok)
            self.assertEqual(audit_files(a,b)['exceptions'],[])
            with self.assertRaises(ValueError):audit_files(a,a)
            os.chmod(b,0o644)
            with self.assertRaises(ValueError):append(b,ok)

    def test_selection_is_fixed_outside_the_trace(self):
        for entry in [dict(ref, after_restart=True), dict(trial, selection='program')]:
            box = summarize([entry], [dict(begin, selection='model'), ok, answer])['totals']['restart']
            self.assertEqual((box['expected'], box['called'], box['synced']), (1, 1, 1))
            self.assertEqual((box['model_expected'], box['spontaneous_rate'], box['model_synced_rate']),
                             (0, None, None))
        for source in [None, '', 'unknown', True]:
            with self.assertRaises(ValueError):
                summarize([dict(trial, selection=source)], [])

    def test_permission_and_omission_are_distinct(self):
        cases = [
            ([permission, answer], 'permission_pending', 'permission_pending'),
            ([dict(ref, stage='miss'), permission, answer], 'missed', 'missed_receive'),
            ([dict(ref, stage='startup_error'), answer], 'startup_failures', 'startup_error'),
            ([], 'unobserved', 'receive_unobserved'),
            ([begin, ok], 'unobserved', 'response_unverified'),
        ]
        for trace, field, reason in cases:
            with self.subTest(trace=trace):
                result = summarize([trial], trace)
                box = result['totals']['restart']
                self.assertEqual((box['model_expected'], box[field], box['called'], box['synced']),
                                 (1, 1, 0, 0))
                self.assertEqual(result['exceptions'][0]['reason'], reason)
                self.assertIsNone(box['model_sync_per_call'])

    def test_first_answer_closes_the_measurement(self):
        for trace in [[answer], [dict(ref, stage='miss')], [permission, answer],
                      [dict(ref, stage='backfill')], [dict(begin, replay=True)],
                      [begin, ok, dict(answer, replay=True)], [begin, ok, begin]]:
            with self.subTest(trace=trace):
                box = summarize([trial], trace+[begin, ok, answer])['totals']['restart']
                self.assertEqual((box['spontaneous'], box['assisted'], box['model_synced']), (0, 0, 0))
        for trace in [[begin, answer, ok], [begin, dict(ok, ack=False), answer, begin, ok, answer]]:
            box = summarize([trial], trace)['totals']['restart']
            self.assertEqual((box['spontaneous'], box['model_synced'], box['handoff']), (1, 0, 0))

    def test_condition_totals_use_counts_across_modes(self):
        plan, trace = [], []
        cases = [
            ('GENERAL', True, 'model', [begin, ok, answer]),
            ('MOTHER', True, 'model', [permission, begin, ok, answer]),
            ('MOTHER', True, 'model', [permission, answer]),
            ('FATHER', True, 'program', [begin, ok]),
            ('FATHER', False, 'model', [begin, ok, answer]),
        ]
        for index, (mode, cold, source, rows) in enumerate(cases, 1):
            key = dict(mode=mode, cid='test-chat', event=str(index))
            plan.append(dict(key, after_restart=cold, selection=source))
            trace.extend(dict(row, seq=index, **key) for row in rows)
        result = summarize(plan, trace)
        box = result['totals']['restart']
        self.assertEqual((box['expected'], box['called'], box['synced']), (4, 3, 3))
        self.assertEqual((box['model_expected'], box['spontaneous'], box['assisted']), (3, 1, 1))
        self.assertEqual((box['spontaneous_rate'], box['model_synced_rate'], box['model_sync_per_call']),
                         (1/3, 2/3, 1))
        self.assertEqual(result['groups']['MOTHER']['restart']['permission_pending'], 1)
        self.assertEqual(result['totals']['normal']['spontaneous_rate'], 1)

if __name__=='__main__': unittest.main()
