"""Synthetic authenticated voice journal. No live prompts, audio or account."""
from dataclasses import replace
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_restart_session as restart
import test_restart_migration as migration
from peos_call_timing import TimedLedger
from peos_restart import Hold
from peos_scoped_ledger import lines, stamp
from peos_voice_resume import build_voice_batch, VoiceEvent
from peos_voice_route import Origin


def events(key):
    return (VoiceEvent(key+'-a', Origin.VOICE, '合成入力', '合成応答'),
            VoiceEvent(key+'-b', Origin.VOICE_TRANSCRIPT, '合成字幕'))


class VoiceResume(unittest.TestCase):
    def setUp(self):
        self.host = restart.RestartSessionTests()
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.f = self.host.f
        self.store = self.f.remote
        self.cid = self.f.s.cid
        self.approvals = {}
        self.store.voice_batches = self.lookup

    def lookup(self, binding, cid, base, target):
        self.assertEqual((binding, cid), (self.f.binding, self.cid))
        self.assertEqual(target, stamp(self.store.saved))
        return [self.approvals[i] for i in range(base['version']+1, target['version']+1)]

    def batch(self, key='first', *, cid=None):
        base = self.store.saved
        batch = events(key)
        ack = self.store.replace(base.version, build_voice_batch(base, cid or self.cid, batch))
        self.approvals[ack.version] = (ack, batch)
        return self.store.saved

    def first(self, mode='GENERAL'):
        self.host.enroll(mode)
        turn = self.host.turn('one')
        self.host.session().confirm('one', turn['prepared_response'])
        return turn['prepared_response']

    def test_consecutive_batches_then_two_cold_text_turns(self):
        previous = self.first('MOTHER')
        self.batch()
        before = self.batch('next')
        self.f.db.unlink()
        self.f.remote = timer = TimedLedger(self.store)
        second = self.host.turn('two')
        self.f.assert_full_review(second, self.f.seen[-1])
        self.assertEqual(second['receipt']['ledger_seq'], 6)
        self.assertTrue(self.store.saved.data.startswith(before.data))
        self.assertEqual(self.store.saved.version, before.version+1)
        self.assertEqual([x[0] for x in timer.report()['intervals']].count('save'), 1)
        rows = lines(self.store.saved.data)
        self.assertEqual(rows[-1]['previous_assistant_final']['assistant_verbatim'], previous)
        self.assertEqual(rows[-1]['previous_preprocessing_receipt']['turn_id'], 'one')
        self.assertTrue(all(r['user_turn_observed_at_jst'] is None and
                            'user_verbatim' not in r for r in rows[1:-1]))
        self.host.session().confirm('two', second['prepared_response'])
        self.f.db.unlink()
        self.assertIsNone(self.host.turn('two'))
        with self.assertRaises(Hold):
            self.host.turn('first-a')
        self.assertEqual(self.host.turn('three')['receipt']['ledger_seq'], 7)
        self.assertEqual(self.store.writes, 5)

    def test_before_first_text_and_separated_batches(self):
        self.host.enroll()
        self.batch()
        one = self.host.turn('one')
        self.assertEqual(one['receipt']['ledger_seq'], 3)
        self.host.session().confirm('one', one['prepared_response'])
        self.batch('next')
        self.assertEqual(self.host.turn('two')['receipt']['ledger_seq'], 6)

    def test_unknown_or_unbound_source(self):
        self.first()
        saved = self.batch()
        ack, originals = self.approvals[saved.version]
        for bad in (replace(ack, success=False), replace(ack, version=ack.version+1),
                    replace(ack, binding=replace(ack.binding, stable_id='different')),
                    replace(ack, file_id='changed')):
            self.approvals[saved.version] = bad, originals
            with self.assertRaises(Hold):
                self.host.turn('two')
        self.approvals.clear()
        with self.assertRaises(Hold):
            self.host.turn('two')
        del self.store.voice_batches
        with self.assertRaises(Hold):
            self.host.turn('two')
        self.assertEqual(self.store.writes, 2)

    def test_bad_prefix_suffix_or_readback(self):
        self.first()
        saved = self.batch()
        for raw in (saved.data.replace('うん'.encode(), 'はい'.encode()),
                    saved.data.replace(b'VOICE_TRANSCRIPT', b'TEXT'),
                    saved.data.replace(b'null', b'"invented"'),
                    saved.data.rsplit(b'\n', 2)[0]+b'\n'):
            self.assertNotEqual(raw, saved.data)
            self.store.saved = replace(saved, data=raw)
            with self.assertRaises(Hold):
                self.host.turn('two')
        self.store.saved = saved
        self.store.fault = 'readback'
        with self.assertRaises(Hold):
            self.host.turn('two')
        self.assertEqual(self.store.writes, 2)
        self.store.fault = ''
        self.assertEqual(self.host.turn('two')['receipt']['ledger_seq'], 4)

    def test_other_conversation_and_origin_changes(self):
        self.first()
        for origin in (Origin.UNKNOWN, Origin.TEXT, 'VOICE'):
            with self.assertRaises(Hold):
                build_voice_batch(self.store.saved, self.cid, [VoiceEvent('x', origin, '入力')])
        self.batch(cid='other-chat')
        with self.assertRaises(Hold):
            self.host.turn('two')
        self.assertEqual(self.store.writes, 2)

    def test_reserved_voice_id_never_becomes_text(self):
        self.first()
        self.batch()
        with self.assertRaises(Hold):
            self.host.turn('first-b')
        self.assertEqual(self.host.turn('two')['receipt']['ledger_seq'], 4)

    def test_unconfirmed_release_stays_on_hold(self):
        self.host.enroll()
        one = self.host.turn('one')
        self.batch()
        with self.assertRaises(Hold):
            self.host.turn('two')
        with self.assertRaises(Hold):
            self.host.session().confirm('one', one['prepared_response'])
        self.assertEqual(self.store.writes, 2)

    def test_after_verified_migration(self):
        host = migration.Migration()
        host.setUp()
        self.addCleanup(host.doCleanups)
        session = host.prepare()
        session.migrate_restart(**host.params)
        before = host.store.saved
        batch = events('voice')
        ack = host.store.replace(before.version, build_voice_batch(before, session.cid, batch))
        host.store.voice_batches = lambda *args: [(ack, batch)]
        host.db.unlink()
        turn = host.open().dispatch('next', '次の話', topic='chat', generator=self.f.respond,
                                    reviewer=restart.fx.evaluate, inspect=restart.fx.accepted)
        self.assertEqual(turn['receipt']['ledger_seq'], 7)
        self.assertTrue(host.open().confirm('next', turn['prepared_response'])['matched'])


if __name__ == '__main__':
    unittest.main()
