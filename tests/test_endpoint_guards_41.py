"""Host-evidence recovery. Synthetic scoped session; no production endpoint or model."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import test_scoped_session as fixture
from peos_clock_receipt import wall
from peos_endpoint_resume import ticket, recover
from peos_reply_evidence import visible_reply
from peos_scoped_ledger import lines


class Source:
    def __init__(self, binding, item):
        self.binding = binding
        self.items = [item]
        self.lookups = []
        self.action = None

    def lookup(self, key):
        self.lookups.append(deepcopy(key))
        if self.action:
            self.action()
        return deepcopy(self.items)


class FinalRecovery(unittest.TestCase):
    def setUp(self):
        u = self.u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.rights.add('final_history')
        u.s.boot('start', expected=0)
        self.record = u.turn('b', '水曜から木曜に訂正。', kind='CORRECTION')
        self.receipt = self.record['receipt']
        self.key = ticket(u.s, 'b')
        self.observed = '確定原文。\n木曜に変更したよ。'
        self.assertNotEqual(self.observed, self.record['prepared_response'])
        self.event = dict(target=deepcopy(self.key), message_id='m1', phase='FINAL_COMMITTED',
                          reply=visible_reply(self.receipt, self.observed, wall()))
        self.src = Source(u.binding, self.event)
        u.s = u.open()

    def local(self):
        with self.u.s.transaction(readonly=True) as db:
            return (self.u.s.load(db), db.execute('SELECT * FROM journal ORDER BY rowid').fetchall())

    def run_recovery(self):
        u = self.u
        old = (u.remote.saved, u.remote.writes)
        r = recover(u.s, 'b', self.src)
        self.assertEqual((u.remote.saved, u.remote.writes), old)
        return r['status']

    def reject(self):
        original = self.local()
        self.assertIn(self.run_recovery(), ('PENDING', 'HELD'))
        self.assertEqual(self.local(), original)
        self.assertIsNone(original[0]['sent']['b']['observed'])

    def test_source_scope_prior_to_lookup(self):
        for k in ('principal', 'namespace', 'local_id', 'stable_id'):
            with self.subTest(field=k):
                self.src.binding = replace(self.u.binding, **{k: 'elsewhere'})
                self.reject()
                self.assertEqual(self.src.lookups, [])

    def test_access_revoked_before_read(self):
        self.u.rights.remove('final_history')
        self.reject()
        self.assertFalse(self.src.lookups)

    def test_access_revoked_at_lookup(self):
        self.src.action = lambda: self.u.rights.remove('final_history')
        self.reject()
        self.assertTrue(self.src.lookups)

    def test_source_switched_at_lookup(self):
        self.src.action = lambda: setattr(self.src, 'binding', replace(self.u.binding, namespace='elsewhere'))
        self.reject()

    def test_no_record_or_read_error_does_not_confirm_draft(self):
        self.src.items = []
        self.reject()
        def failed():
            raise OSError('fixture unavailable')
        self.src.action = failed
        self.reject()

    def test_wrong_target_or_version(self):
        self.src.items = [dict(self.event, target={})]
        self.reject()
        other = deepcopy(self.key)
        for name in self.key:
            with self.subTest(key=name):
                altered = dict(other)
                altered[name] = other[name]+1 if type(other[name]) is int else 'different'
                self.src.items = [dict(self.event, target=altered)]
                self.reject()

    def test_reply_must_belong_to_exact_user_turn(self):
        for name, value in [('conversation_id','another'), ('in_reply_to_turn_id','other'),
                            ('in_reply_to_ledger_seq', self.receipt['ledger_seq']+1),
                            ('in_reply_to_ledger_seq', True)]:
            with self.subTest(key=name, value=value):
                self.src.items = [dict(self.event, reply=dict(self.event['reply'], **{name:value}))]
                self.reject()

    def test_no_draft_or_excerpt(self):
        self.src.items = [dict(self.event, phase='PREPARED')]
        self.reject()
        self.src.items = [dict(self.event, reply=visible_reply(
            self.receipt, '木曜', wall(), status='EXCERPT'))]
        self.reject()
        self.src.items = [dict(self.event, reply=dict(self.event['reply'], channel='draft'))]
        self.reject()

    def test_message_id_required(self):
        self.src.items = [dict(self.event, message_id='')]
        self.reject()

    def test_digest_and_observation_time(self):
        for key, value in [('assistant_verbatim','altered'), ('sha256_utf8','0'*64),
                           ('captured_at_jst','invalid'), ('captured_at_jst','2000-01-01T00:00:00+09:00'),
                           ('captured_at_jst','2999-12-31T23:59:59+09:00')]:
            with self.subTest(key=key,value=value):
                self.src.items = [dict(self.event, reply=dict(self.event['reply'], **{key:value}))]
                self.reject()

    def test_two_conflicting_visible_records(self):
        self.src.items.append(dict(self.event, message_id='m2',
                                   reply=visible_reply(self.receipt,'別の確定原文。',wall())))
        self.reject()

    def test_recovered_body_observation_time_and_idempotence(self):
        self.assertEqual(self.run_recovery(),'RECOVERED')
        state, journal = self.local()
        b = state['sent']['b']
        self.assertEqual(b['observed'], self.observed)
        self.assertEqual(b['report']['final_observation'],'POST_SEND_MISMATCH')
        self.assertEqual(b['report']['actual_client_display'],'UNOBSERVED')
        self.assertEqual(state['history'][-1]['text'],self.observed)
        self.assertEqual(len(journal),1)
        self.assertEqual(len(state['pending']),1)
        self.assertEqual(state['pending'][0]['final'],self.event['reply'])
        self.assertEqual(self.run_recovery(),'ALREADY')
        self.assertEqual(self.local(),(state,journal))
        self.u.confirmed('c','直前の訂正は？')
        row = lines(self.u.remote.saved.data)[-1]
        self.assertEqual(row['previous_assistant_final'], self.event['reply'])
        self.assertEqual(row['previous_preprocessing_receipt'], self.receipt)
        self.assertEqual(self.u.remote.writes,2)

    def test_matching_confirmed_body(self):
        self.src.items = [dict(self.event, reply=visible_reply(
            self.receipt,self.record['prepared_response'],wall()))]
        self.assertEqual(self.run_recovery(),'RECOVERED')
        state, _ = self.local()
        self.assertEqual(state['sent']['b']['report']['final_observation'],'MATCH')
        self.assertEqual(len(state['pending']),1)

if __name__=='__main__':
    unittest.main()

# Run with unittest discovery from the package root.
