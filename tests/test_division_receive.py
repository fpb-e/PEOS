"""Negative cases and delayed host confirmation, separate from the measurement."""
from dataclasses import asdict
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tools'), str(ROOT/'tests')]
import test_library_checkpoint as library
import test_restart_session as sessions
from peos_division_receive import bound_session, receive
from peos_restart import Hold


class DivisionBindings(unittest.TestCase):
    def setUp(self):
        provider = self.provider = library.LibraryCheckpointTests()
        provider.setUp()
        self.addCleanup(provider.doCleanups)
        example = sessions.RestartSessionTests()
        example.setUp()
        self.addCleanup(example.doCleanups)
        example.enroll()
        provider.enroll = False
        f = self.fixture = example.f
        session = example.session()
        self.binding = dict(mode='GENERAL', cid=session.cid, identity={'account':'demo'},
                            binding=asdict(session.binding), database=session.path.name,
                            checkpoint=session._restart.vault.slot+'.checkpoint',
                            directory_id='folder', file_id='stable', minimum_version=provider.version)
        self.auth = dict(identity={'account':'demo'}, access=session.access,
                         adapter=f.remote, authorize=session.authorize)
        self.events = []
        shutil.rmtree(f.db.parent)
        self.move()

    def move(self):
        if hasattr(self, 'work'):
            self.work.cleanup()
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.path = Path(self.work.name).resolve()

    def call(self, event='one', text='うん', **changes):
        return receive(ROOT, self.path, dict(self.binding, **changes), event, text,
                       reviewer=sessions.fx.evaluate, generator=self.fixture.respond,
                       inspect=sessions.fx.accepted, emit=self.events.append, **self.auth)

    def test_changed_binding_holds_before_restore(self):
        for overrides in (dict(mode='MOTHER'), dict(cid='alien'), dict(identity={'account':'other'}),
                          dict(checkpoint='other.checkpoint'), dict(database='../other.db'),
                          dict(directory_id='other'), dict(file_id='other'), dict(minimum_version=1),
                          dict(binding=dict(self.binding['binding'], stable_id='other'))):
            self.move()
            self.events.clear()
            with self.subTest(keys=list(overrides)), self.assertRaises(Hold):
                self.call(**overrides)
            self.assertFalse((self.path/'runtime').exists())
            self.assertEqual([row['stage'] for row in self.events], ['receive'])
        self.assertEqual(self.provider.version, 0)
        self.assertEqual(self.fixture.remote.writes, 0)

    def test_release_then_move_before_observation(self):
        _, issued = self.call()
        self.move()
        self.assertIsNone(self.call()[1])
        with self.assertRaises(Hold):
            self.call('two')
        self.move()
        rebound = bound_session(ROOT, self.path, self.binding, **self.auth)
        self.assertTrue(rebound.confirm('one', issued['prepared_response'])['matched'])
        self.move()
        self.assertIsNone(self.call()[1])
        with self.assertRaises(Hold):
            self.call(text='changed')
        self.assertEqual(self.call('two')[1]['receipt']['ledger_seq'], 2)
        self.assertEqual((self.fixture.remote.writes, len(self.fixture.seen)), (2, 2))
        self.assertEqual([e['writes'] for e in self.events if e['stage'] == 'duplicate'], [0, 0])

    def test_unknown_ack_after_move_has_no_success_or_automatic_retry(self):
        self.fixture.remote.fault = 'unknown'
        with self.assertRaises(Hold):
            self.call()
        self.fixture.remote.fault = ''
        self.move()
        with self.assertRaises(Hold):
            self.call()
        self.assertEqual([row['stage'] for row in self.events], ['receive', 'receive'])
        self.assertEqual(self.fixture.remote.writes, 1)
        self.assertFalse(self.fixture.seen)


if __name__ == '__main__':
    unittest.main()
