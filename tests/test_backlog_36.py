"""Synthetic Session tests. Ledger versions and row counts are independent."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'tools')]
import test_scoped_session as fixture
from peos_delivery import DeliveryHold, first_line
from peos_scoped_ledger import encode, lines


class LocalConfirmationTests(unittest.TestCase):
    def start(self, switch=False):
        u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        seed = ''.join(encode(dict(conversation_id='seed', turn_id=str(i), ledger_seq=i))+'\n'
                       for i in range(1, 264)).encode()
        u.remote.saved = replace(u.remote.saved, data=seed, version=259)
        if switch:
            u.s.boot('start', expected=0)
            u.s.boot('name', event='NAME', name='テスト', expected=1)
        else:
            u.s.transition(u.notice())
            u.s.boot('start', expected=1)
        u.confirmed('prior')
        if switch:
            u.s.transition(u.notice())
        self.assertEqual((u.remote.saved.version, len(lines(u.remote.saved.data))), (260, 264))
        return u

    def offline(self, u):
        old = u.remote.saved
        for i in range(3):
            u.s = u.open(adapter=None)
            tid = 'offline'+str(i)
            result = u.confirmed(tid, '切断中の試験')
            self.assertEqual(result['receipt']['sync'], 'DISCONNECTED')
            self.assertFalse(u.s.confirm(tid, result['prepared_response']))
            self.assertNotIn('prior_local_unconfirmed', result['receipt'])
            self.assertEqual(u.remote.saved, old)
        u.s = u.open()

    def test_explicit_and_ordinary_after_restart(self):
        for switch in (False, True):
            for explicit in (False, True):
                with self.subTest(switch=switch, explicit=explicit):
                    u = self.start(switch)
                    self.offline(u)
                    for i, tid in enumerate(('reconnect', 'following')):
                        u.s = u.open()
                        snap, calls = u.remote.saved, u.remote.writes
                        q = '台帳を同期して。' if explicit and i == 0 else 'この案はどう思う？'
                        result = u.confirmed(tid, q)
                        r = result['receipt']
                        self.assertEqual((r['sync'], r['ack'], r['readback']), ('VERIFIED', True, 'MATCH'))
                        self.assertEqual(r['prior_local_unconfirmed'], 3)
                        self.assertIn('今回分は同期・照合済み（過去のローカル記録3件は同期未確認）', result['first_line'])
                        self.assertEqual(u.remote.writes, calls+1)
                        rows = lines(u.remote.saved.data)
                        self.assertTrue(u.remote.saved.data.startswith(snap.data))
                        self.assertEqual((u.remote.saved.version, len(rows)), (261+i, 265+i))
                        self.assertEqual(rows[-1]['turn_id'], tid)
                        self.assertEqual(rows[-1]['previous_assistant_final']['in_reply_to_turn_id'],
                                         ('prior', 'reconnect')[i])
                        self.assertNotIn('切断中の試験'.encode(), u.remote.saved.data)
                        with u.s.transaction(readonly=True) as db:
                            state = u.s.load(db)
                            for k in range(3):
                                entry = state['sent']['offline'+str(k)]
                                self.assertEqual(entry['local_supplement']['receipt']['sync'], 'DISCONNECTED')
                            self.assertEqual([p['receipt']['turn_id'] for p in state['pending']], [tid])
                    for n in (True, 0, -1, '3'):
                        with self.assertRaises(DeliveryHold):
                            first_line(dict(r, prior_local_unconfirmed=n), False)

    def test_permission_and_conversation_boundaries(self):
        u = self.start()
        self.offline(u)
        u.s = u.open('other')
        u.s.install()
        other = u.confirmed('reconnect')
        u.s = u.open()
        u.rights.remove('history')
        hidden = u.confirmed('restricted')
        for result in (other, hidden):
            self.assertNotIn('prior_local_unconfirmed', result['receipt'])
            self.assertNotIn('過去のローカル記録', result['first_line'])
        u.rights.add('history')
        self.assertEqual(u.confirmed('allowed')['receipt']['prior_local_unconfirmed'], 3)

    def test_no_leak_on_held_retry(self):
        u = self.start()
        self.offline(u)
        result = u.turn('blocked', route=lambda frame: replace(frame, body='changed'))
        self.assertEqual(result['delivery'], 'HELD')
        calls = u.remote.writes
        u.rights.remove('history')
        u.s = u.open()
        hidden = u.confirmed('blocked')
        self.assertNotIn('prior_local_unconfirmed', hidden['receipt'])
        self.assertNotIn('過去のローカル記録', hidden['first_line'])
        self.assertEqual(calls, u.remote.writes)

    def test_unobserved_and_reconciled_are_not_gaps(self):
        u = self.start()
        u.s = u.open(adapter=None)
        u.turn('unconfirmed')
        u.s = u.open()
        u.remote.fault = 'missing_ack'
        self.assertEqual(u.confirmed('known')['receipt']['sync_state'], 'RECONCILED')
        u.remote.fault = ''
        result = u.confirmed('clean')
        self.assertNotIn('prior_local_unconfirmed', result['receipt'])
        self.assertEqual(result['first_line'].split('｜')[-1], '同期・照合済み')

    def test_held_retry_rechecks_destination(self):
        u = self.start()
        self.offline(u)
        result = u.turn('blocked', route=lambda frame: replace(frame, body='changed'))
        self.assertEqual(result['delivery'], 'HELD')
        other = fixture.Storage(replace(u.binding, principal='different'))
        u.s = u.open(adapter=other)
        hidden = u.confirmed('blocked')
        self.assertNotIn('prior_local_unconfirmed', hidden['receipt'])
        self.assertNotIn('過去のローカル記録', hidden['first_line'])
        self.assertEqual((other.reads, other.writes), (0, 0))


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
