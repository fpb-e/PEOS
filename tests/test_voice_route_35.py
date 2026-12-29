"""Synthetic input-origin routing. No audio, live accounts, or model calls."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
from compat_magi import compat_review
from peos_division_core import DivisionRuntime
from peos_generation import CHECKS, checked, received
from peos_scoped_ledger import Binding, lines
from peos_scoped_session import Notice, Session
from peos_short_preprocess import DurableTurnJournal, ShortPreprocessor, SyntheticAckStore
from peos_voice_route import InputRouter, Origin
from test_scoped_session import Storage, accepted, evaluate


class VoiceRoute(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.origins = {'v': Origin.VOICE, 'asr': Origin.VOICE_TRANSCRIPT}
        self.access = True
        self.body = Mock(return_value='合成の返答。')
        self.ordinary = Mock(return_value='ordinary')
        self.confirm = Mock()
        self.router = self.bind(self.ordinary, self.confirm)

    def bind(self, normal, confirm):
        return InputRouter(authorized=lambda: self.access, origin_for=self.origins.get,
                           ordinary=normal, voice_body=self.body, confirm_text=confirm)

    def test_text_and_unknown_do_not_infer_from_payload(self):
        for i, source in enumerate((Origin.TEXT, None, Origin.UNKNOWN, 'VOICE', True)):
            tid = 'text' + str(i)
            self.origins[tid] = source
            text = 'ねえ、「音声で」と書いたよ。声で読み上げて。'
            self.assertEqual(self.router.dispatch(tid, text), 'ordinary')
            self.ordinary.assert_called_with(tid, text)
        self.body.assert_not_called()

    def test_missing_metadata_in_a_new_turn_resumes_normal(self):
        self.router.dispatch('v', '声')
        self.assertEqual(self.router.dispatch('text', '声'), 'ordinary')
        self.ordinary.assert_called_once_with('text', '声')

    def test_no_voice_based_authorization(self):
        self.access = False
        for tid in ('v', 'asr', 't'):
            with self.assertRaises(PermissionError):
                self.router.dispatch(tid, '本人です。')
        self.ordinary.assert_not_called()
        self.body.assert_not_called()

    def test_voice_final_cannot_be_attached_or_reclassified(self):
        self.router.dispatch('asr', '認識済み')
        self.assertIsNone(self.router.confirm('asr'))
        self.origins.clear()
        with self.assertRaises(ValueError):
            self.router.dispatch('asr', '認識済み')
        with self.assertRaises(ValueError):
            self.router.confirm('missing')
        self.confirm.assert_not_called()
        self.ordinary.assert_not_called()

    def test_failed_voice_body_never_retries_as_text(self):
        self.body.return_value = None
        with self.assertRaises(ValueError):
            self.router.dispatch('v', '例')
        self.assertIsNone(self.router.confirm('v'))
        self.ordinary.assert_not_called()

    def test_host_keeps_correction_outside_ledger_and_checks_both_bodies(self):
        rt, _, store, _, _ = self.runtime('GENERAL')
        history = []
        inspect = Mock(return_value=dict.fromkeys(CHECKS, True))

        def body(tid, text):
            ctx = dict(question=text, history=list(history), role=rt.coordinate)
            reply = received(ctx, '了解。' if tid == 'v' else '訂正を踏まえた回答。')
            answer = checked(ctx, reply, inspect)
            history.append(dict(text=text, role=rt.coordinate))
            return answer

        def normal(tid, text):
            return rt.dispatch(tid, text, [], lambda: body(tid, text), review=compat_review)

        route = InputRouter(authorized=lambda: True, origin_for=self.origins.get,
                            ordinary=normal, voice_body=body, confirm_text=self.confirm)
        route.dispatch('v', '訂正。水曜から木曜に変更。')
        route.dispatch('b', 'では何曜日？')
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(inspect.call_args.args[0]['history'],
                         [dict(text='訂正。水曜から木曜に変更。', role='GENERAL')])
        self.assertNotIn('木曜'.encode(), store.data)
        self.assertEqual(json.loads(store.data)['turn_id'], 'b')

    def runtime(self, role):
        j = DurableTurnJournal(self.tmp / role / 'synthetic.jsonl')
        store = SyntheticAckStore(identity=role)
        clock = Mock(return_value='2032-04-05T06:07:08+09:00')
        driver = ShortPreprocessor(j, store, role, 0, clock=clock)
        runtime = DivisionRuntime(ROOT, coordinate=role, namespace=role,
            selected_mode='FULL', preprocessor=driver,
            authorized_scope=dict(namespace=role, clock=True, record=True, sync=True))
        normal = Mock(side_effect=lambda t, s: runtime.dispatch(t, s, [], lambda: '本文', review=compat_review))
        return runtime, driver, store, self.bind(normal, self.confirm), normal

    def test_all_three_profiles_text_voice_transcript_text(self):
        for role in ('GENERAL', 'MOTHER', 'FATHER'):
            with self.subTest(role=role):
                rt, driver, store, route, normal = self.runtime(role)
                first = route.dispatch('a', '一つ目')
                self.assertEqual(first['status'], 'SYNC_ACKNOWLEDGED')
                self.assertEqual(driver.clock.call_count, 2)
                before = driver.journal.path.read_bytes(), driver.ack_path.read_bytes()
                with patch.object(driver, 'dispatch', side_effect=AssertionError), \
                     patch('peos_clock_receipt.finish', side_effect=AssertionError):
                    for tid in ('v', 'asr'):
                        reply = route.dispatch(tid, '声での訂正')
                        self.assertEqual(reply, dict(prefix='', receipt=None, prepared_response='合成の返答。'))
                        self.body.assert_called_with(tid, '声での訂正')
                        self.assertIsNone(route.confirm(tid))
                        self.assertEqual((normal.call_count, driver.clock.call_count,
                            driver.journal.append_count, len(store.sync_calls), store.readback_calls),
                            (1, 2, 1, 1, 0))
                        self.assertEqual(before, (driver.journal.path.read_bytes(), driver.ack_path.read_bytes()))
                self.assertEqual(route.dispatch('b', '二つ目')['status'], 'SYNC_ACKNOWLEDGED')
                self.assertEqual(rt.coordinate, role)
                self.assertEqual([json.loads(x)['turn_id'] for x in store.data.splitlines()], ['a', 'b'])
                self.assertEqual((driver.clock.call_count, len(store.sync_calls)), (4, 2))
                self.assertTrue(route.dispatch('b', '二つ目')['duplicate_retry'])
                self.assertEqual((driver.journal.append_count, len(store.sync_calls)), (2, 2))
                self.confirm.assert_not_called()

    def test_pause_and_explicit_exemption_survive_voice(self):
        rt, driver, store, route, _ = self.runtime('GENERAL')
        rt.paused = True
        rt.exempt_turn = 'later'
        route.dispatch('v', '例')
        self.assertEqual(route.dispatch('a', '文字')['status'], 'PAUSED')
        rt.paused = False
        route.dispatch('asr', '例')
        self.assertEqual(route.dispatch('later', '文字')['status'], 'ONE_TURN_EXEMPT')
        self.assertEqual(route.dispatch('b', '文字')['status'], 'SYNC_ACKNOWLEDGED')
        self.assertEqual((driver.journal.append_count, len(store.sync_calls)), (1, 1))

    def scoped(self, role):
        binding = Binding('synthetic', role, 'local', 'test-store')
        storage = Storage(binding)
        rights = {'session', 'local', 'history', 'processor', 'read', 'update', 'readback'}
        session = Session(ROOT, self.tmp / (role + '.sqlite'), binding, 'example',
                          access=lambda *_: rights, authorize=lambda *_: True, adapter=storage)
        session.install(stored=4)
        if role == 'MOTHER':
            session.transition(Notice(role, session.cid, 0, 'GENERAL', role, 'fixture',
                                      'notice', 1, int(time.time()) + 300))
        observed = {}
        def ordinary(tid, question):
            result = session.dispatch(tid, question, expected=session.resume()['version'],
                generator=lambda ctx, errors: received(ctx, '通常の返答。'),
                inspect=accepted, reviewer=evaluate, topic='demo')
            if result:
                observed[tid] = result['prepared_response']
            return result
        route = self.bind(ordinary, lambda tid: session.confirm(tid, observed[tid]))
        return session, storage, route

    def test_scoped_confirm_and_next_supplement_only_for_text(self):
        for role in ('GENERAL', 'MOTHER'):
            with self.subTest(role=role):
                session, store, route = self.scoped(role)
                first = route.dispatch('a', '一つ目')
                route.confirm('a')
                counts = store.reads, store.writes
                before = session.path.read_bytes()
                with ExitStack() as stack:
                    for name in ('dispatch', 'process', 'confirm', 'transaction', 'resume'):
                        stack.enter_context(patch.object(session, name, side_effect=AssertionError))
                    for name in ('peos_scoped_session.wall', 'peos_clock_receipt.finish',
                                 'peos_scoped_ledger.wall', 'peos_delivery.first_line'):
                        stack.enter_context(patch(name, side_effect=AssertionError))
                    for tid in ('v', 'asr'):
                        route.dispatch(tid, '声での訂正')
                        route.confirm(tid)
                        self.assertEqual(counts, (store.reads, store.writes))
                        self.assertEqual(before, session.path.read_bytes())
                second = route.dispatch('b', '二つ目')
                route.confirm('b')
                self.assertIsNone(route.dispatch('b', '二つ目'))
                self.assertEqual((second['receipt']['sync'], second['after']), ('VERIFIED', role))
                rows = lines(store.saved.data)
                self.assertEqual([r['turn_id'] for r in rows], ['a', 'b'])
                self.assertEqual(store.writes, 2)
                prev = rows[1]['previous_assistant_final']
                self.assertEqual(prev['in_reply_to_turn_id'], 'a')
                self.assertEqual(prev['assistant_verbatim'], first['prepared_response'])
                self.assertEqual(rows[1]['previous_preprocessing_receipt']['turn_id'], 'a')
                for marker in ('声での訂正', '合成の返答'):
                    self.assertNotIn(marker.encode(), store.saved.data)
                self.assertEqual(session.resume()['pending'], 1)

    def test_mother_text_sync_failure_survives_voice(self):
        session, store, route = self.scoped('MOTHER')
        store.fault = 'disconnect'
        t = route.dispatch('a', '文字での依頼')
        self.assertEqual((t['receipt']['sync'], t['receipt']['ack']), ('UNKNOWN', False))
        route.confirm('a')
        counts = store.reads, store.writes
        route.dispatch('v', '声での依頼')
        route.confirm('v')
        self.assertEqual(counts, (store.reads, store.writes))
        with session.transaction(readonly=True) as db:
            saved = session.load(db)['sent']['a']
            self.assertEqual(saved['local_supplement']['receipt']['sync'], 'UNKNOWN')
        store.fault = ''
        self.assertEqual(route.dispatch('b', '文字に復帰')['receipt']['sync'], 'VERIFIED')
        self.assertEqual([r['turn_id'] for r in lines(store.saved.data)], ['b'])


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
