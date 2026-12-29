"""FULL auto-restore with synthetic host rights, private scratch DB and durable vault."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scoped_session as fx
from peos_restart import Hold


class RestartSessionTests(unittest.TestCase):
    def setUp(self):
        self.f = fx.ScopedTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def session(self, account='demo', conversation=None):
        f = self.f
        return fx.Session(fx.ROOT, f.db, f.binding, conversation or f.s.cid,
                          access=lambda b, c: set(f.rights),
                          authorize=lambda b, n: f.auth and n.evidence=='confirmed',
                          adapter=f.remote, restart_dir=f.db.parent/'durable',
                          restart_identity={'account': account})

    def enroll(self, mode='GENERAL'):
        f = self.f
        if mode == 'MOTHER':
            f.s.transition(f.notice())
            f.s.boot('boot', expected=1)
        else:
            f.s.boot('boot', expected=0)
            f.s.boot('name', event='NAME', name='青', expected=1)
        self.assertEqual(self.session().enroll_restart(), 2)

    def turn(self, event, q='うん', *, session=None, **kwargs):
        return (session or self.session()).dispatch(
            event, q, generator=self.f.respond, reviewer=fx.evaluate,
            inspect=fx.accepted, topic='plan', **kwargs)

    def verify_cold(self, mode):
        self.enroll(mode)
        f = self.f
        f.db.unlink()
        first = self.turn('one')
        f.assert_full_review(first, f.seen[-1])
        self.assertEqual(first['after'], mode)
        self.assertEqual(first['receipt']['ledger_seq'], 1)
        body = first['prepared_response']
        f.db.unlink()
        self.assertIsNone(self.turn('one'))
        with self.assertRaises(Hold):
            self.turn('two')
        with self.assertRaises(Hold):
            self.session().confirm('one', body+'!')
        f.db.unlink()
        self.assertTrue(self.session().confirm('one', body)['matched'])
        f.db.unlink()
        self.assertFalse(self.session().confirm('one', body))
        with self.assertRaises(Hold):
            self.turn('one', 'changed')
        with self.assertRaises(Hold):
            self.turn('two', expected=2)
        f.db.unlink()
        second = self.turn('two')
        f.assert_full_review(second, f.seen[-1])
        self.assertEqual(second['after'], mode)
        self.assertEqual(second['receipt']['ledger_seq'], 2)
        self.session().confirm('two', second['prepared_response'])
        f.db.unlink()
        self.assertIsNone(self.turn('one'))
        self.assertIsNone(self.turn('two'))
        self.assertEqual((f.remote.writes, len(f.seen)), (2, 2))
        rows = [json.loads(r) for r in f.remote.saved.data.splitlines()]
        self.assertEqual([r['turn_id'] for r in rows], ['one', 'two'])
        self.assertEqual(rows[1]['previous_assistant_final']['assistant_verbatim'], body)

    def test_cold_general(self):
        self.verify_cold('GENERAL')

    def test_cold_mother(self):
        self.verify_cold('MOTHER')

    def test_no_implicit_enrollment_or_wrong_identity(self):
        with self.assertRaises(Hold):
            self.turn('one')
        with self.assertRaises(Hold):
            self.session().enroll_restart()  # boot still incomplete
        self.enroll()
        with self.assertRaises(Hold):
            self.session().enroll_restart()
        self.f.db.unlink()
        for other in (self.session('other'), self.session(conversation='foreign')):
            with self.assertRaises(Hold):
                self.turn('one', session=other)
            self.assertFalse(self.f.db.exists())
        self.f.rights.remove('history')
        with self.assertRaises(Hold):
            self.turn('one')
        self.assertFalse(self.f.db.exists())
        self.assertEqual(self.f.remote.writes, 0)

    def test_registered_database_rejects_unbound_writer(self):
        self.enroll()
        with self.assertRaises(ValueError):
            self.f.s.dispatch('one', 'うん', expected=2, generator=self.f.respond,
                              reviewer=fx.evaluate, inspect=fx.accepted)
        with self.assertRaises(ValueError):
            self.session('wrong').resume()
        with self.assertRaises(Hold):
            self.session().control(2, paused=True)
        self.assertEqual(self.f.remote.writes, 0)
        self.assertEqual(self.turn('one')['receipt']['ledger_seq'], 1)

    def test_unknown_write_never_retries(self):
        self.enroll()
        f = self.f
        f.remote.fault = 'unknown'
        with self.assertRaises(Hold):
            self.turn('one')
        self.assertTrue(f.remote.saved.data)
        f.remote.fault = ''
        f.db.unlink()
        for event in ('one','two'):
            with self.assertRaises(Hold):
                self.turn(event)
        self.assertEqual((f.remote.writes, len(f.seen)), (1, 0))

    def test_interrupt_after_cas_never_retries(self):
        self.enroll('MOTHER')
        f = self.f
        f.remote.fault = 'crash'
        with self.assertRaises(KeyboardInterrupt):
            self.turn('one')
        f.remote.fault = ''
        f.db.unlink()
        with self.assertRaises(Hold):
            self.turn('two')
        self.assertEqual((f.remote.writes, len(f.seen)), (1, 0))

    def test_changed_head_or_local_data(self):
        self.enroll()
        f = self.f
        first = self.turn('one')
        self.session().confirm('one', first['prepared_response'])
        remote = f.remote.saved
        f.db.unlink()
        for mutant in (replace(remote, version=1), replace(remote, file_id='other'),
                       replace(remote, version=3, file_id='other'),
                       replace(remote, data=remote.data.replace('うん'.encode(), 'そう'.encode()))):
            f.remote.saved = mutant
            with self.assertRaises(Hold):
                self.turn('two')
        f.remote.saved = remote
        f.db.write_bytes(b'incomplete')
        with self.assertRaises(Hold):
            self.turn('two')
        self.assertEqual((f.remote.writes, len(f.seen)), (1, 1))

    def test_race_during_commit(self):
        self.enroll()
        f = self.f
        original = f.remote.read
        count = f.remote.reads
        def raced(**kwargs):
            snap = original(**kwargs)
            if f.remote.reads == count+2:  # after initial preflight
                return replace(snap, file_id='swapped')
            return snap
        f.remote.read = raced
        with self.assertRaises(Hold):
            self.turn('one')
        self.assertEqual((f.remote.writes, len(f.seen)), (0, 0))


if __name__ == '__main__':
    unittest.main()
