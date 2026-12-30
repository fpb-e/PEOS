"""Simulated host, time and output channels. No storage, network or clock access."""
from hashlib import sha256
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from peos_resume_entry import ReadbackOutput, STAGES, resume_entry, summarize_turn
from peos_voice_route import Origin


class EntryTests(unittest.TestCase):
    def setUp(self):
        host = self.host = Mock()
        host.authorize.return_value = True
        host.lookup.return_value = 'READY'
        host.program_pin.return_value = (3, sha256(b'program').hexdigest())
        host.fetch_program.return_value = (3, b'program')

    def invoke(self, text='work', origin=Origin.TEXT, source='CURRENT', **options):
        return resume_entry(self.host, 'turn', text, origin=origin, source=source, **options)

    def test_standalone_boot_only(self):
        self.host.lookup.return_value = 'UNREGISTERED'
        for text in ('「PEOS起動」', 'PEOS起動して', 'PEOS起動\nwork', 'work'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.invoke(text)
        self.host.enroll.assert_not_called()
        self.invoke(' PEOS起動 ')
        self.host.lookup.return_value = 'READY'
        self.invoke('PEOS起動')
        self.host.open_existing.assert_called_once_with('turn', None)
        self.host.enroll.assert_called_once_with('turn')
        self.host.receive.assert_not_called()

    def test_boot_requires_authorized_current_text(self):
        for origin in (Origin.UNKNOWN, Origin.VOICE, Origin.VOICE_TRANSCRIPT, 'TEXT'):
            with self.subTest(origin=origin), self.assertRaises(PermissionError):
                self.invoke('PEOS起動', origin=origin)
        for context in ('QUOTE', 'ARCHIVE'):
            with self.assertRaises(PermissionError):
                self.invoke('PEOS起動', source=context)
        self.host.authorize.return_value = 1
        with self.assertRaises(PermissionError):
            self.invoke('PEOS起動')
        self.host.lookup.assert_not_called()

    def test_unresolved_never_registers(self):
        for state in ('CONFLICT', 'PENDING', 'UNREGISTERED', None):
            self.host.lookup.return_value = state
            with self.subTest(state=state), self.assertRaises(ValueError):
                self.invoke('PEOS起動', interrupted=True)
        self.host.enroll.assert_not_called()
        self.host.open_existing.assert_not_called()

    def test_cold_start_one_entry_overlaps_reads_with_unpack(self):
        ready = Barrier(3, timeout=5)
        self.host.fetch_ledger.side_effect = lambda: (ready.wait(), 'ledger')[1]
        self.host.fetch_checkpoint.side_effect = lambda: (ready.wait(), 'point')[1]
        self.host.unpack.side_effect = lambda raw: ready.wait()
        self.invoke(cold=True)
        self.host.fetch_program.assert_called_once_with(3)
        self.host.unpack.assert_called_once_with(b'program')
        self.host.receive.assert_called_once_with('turn', 'work', ('ledger', 'point'), None)
        self.host.enroll.assert_not_called()

    def test_unverified_program_cannot_run(self):
        for version, raw in ((2, b'program'), (3, b'different')):
            self.host.fetch_program.return_value = (version, raw)
            with self.assertRaises(ValueError):
                self.invoke(cold=True)
        self.host.receive.assert_not_called()
        self.host.unpack.assert_not_called()

    def test_staging_error_does_not_fall_back_to_registration(self):
        self.host.fetch_checkpoint.side_effect = OSError
        with self.assertRaises(OSError):
            self.invoke(cold=True)
        self.host.enroll.assert_not_called()
        self.host.receive.assert_not_called()

    def test_warm_probes_exact_with_independent_inspection(self):
        inspect = Mock()
        for text in ('とりあえず入力', '時間計測用入力', '確認用'):
            self.invoke(text, probe_inspector=inspect)
            self.host.receive.assert_called_with('turn', text, None, inspect)
        for text, options in (('確認用 ', {}), ('確認用に変更して', {}), ('確認用', {'draft': True}),
                              ('確認用', {'interrupted': True}), ('時間計測用入力\n作成', {})):
            self.invoke(text, probe_inspector=inspect, **options)
            self.host.receive.assert_called_with('turn', text, None, None)
        self.invoke('確認用')
        self.host.receive.assert_called_with('turn', '確認用', None, None)
        self.host.fetch_program.assert_not_called()

    def test_running_and_completed_skip_duplicate_entry(self):
        self.host.lookup.return_value = 'RUNNING'
        self.invoke(cold=True)
        self.host.poll_existing.assert_called_once_with('turn')
        for state in ('COMMITTED', 'RELEASED'):
            self.host.lookup.return_value = state
            self.assertIsNone(self.invoke(cold=True))
        self.host.fetch_program.assert_not_called()
        self.host.receive.assert_not_called()


class OutputTests(unittest.TestCase):
    def test_available_within_initial_wait(self):
        wait = Mock(return_value=('run', 'turn', 'frame'))
        output = ReadbackOutput('run', 'turn', wait)
        self.assertEqual(output.read(), 'frame')
        with self.assertRaises(ValueError):
            output.read()
        wait.assert_called_once_with('run', 2800)

    def test_across_deadline_only_polls_same_execution(self):
        ready_ms = 2801
        def wait(run, timeout):
            return (run, 'turn', None if timeout is not None and timeout < ready_ms else 'frame')
        callback = Mock(side_effect=wait)
        output = ReadbackOutput('run', 'turn', callback)
        self.assertIsNone(output.read())
        self.assertEqual(output.read(), 'frame')
        self.assertEqual(callback.call_args_list, [call('run', 2800), call('run', None)])

    def test_crossed_output_and_lost_response_hold(self):
        for bad in [('other', 'turn', 'result'), ('run', 'other', None), OSError()]:
            wait = Mock(side_effect=[bad])
            output = ReadbackOutput('run', 'turn', wait)
            with self.assertRaises((OSError, ValueError)):
                output.read()
            with self.assertRaises(ValueError):
                output.read()
            self.assertEqual(wait.call_count, 1)


class TimeTests(unittest.TestCase):
    def setUp(self):
        self.t = dict(zip(STAGES, range(100, 220, 10)))
        self.calls = [('direct', 'lookup', 100, 110), ('direct', 'lookup', 120, 130),
                      ('direct', 'save', 130, 140), ('direct', 'readback', 140, 150),
                      ('direct', 'lookup', 180, 190), ('direct', 'save', 190, 200),
                      ('direct', 'lookup', 200, 205), ('direct', 'readback', 200, 210)]

    def test_union_and_distinct_receipts(self):
        report = summarize_turn('warm', 'synthetic', self.t, self.calls)
        self.assertEqual((report['total_ns'], report['wait_ns']), (110, 70))
        self.assertTrue(report['direct_422'])
        self.assertIsNone(report['displayed_ns'])
        self.assertEqual(report['intervals_ns']['receive'], 10)
        self.assertEqual(report['since_prepare_ns']['generator_received'], 60)
        self.assertEqual(report['since_prepare_ns']['outer_received'], 70)

    def test_extra_and_development_calls_do_not_pad_direct_totals(self):
        calls = self.calls + [('extra', 'readback', 100, 109), ('extra', 'readback', 102, 110),
                              ('development', 'lookup', 111, 117)]
        report = summarize_turn('migration', 'synthetic', self.t, calls)
        self.assertEqual(report['counts']['extra']['readback'], 2)
        self.assertEqual(report['counts']['development']['lookup'], 1)
        self.assertTrue(report['direct_422'])
        self.assertEqual(report['wait_ns'], 76)
        self.assertFalse(summarize_turn('cold', 'synthetic', self.t, calls[1:])['direct_422'])

    def test_no_imputed_replay_measurements(self):
        t = dict.fromkeys(STAGES)
        t.update(prepare=10, receive=20, verified=40)
        r = summarize_turn('redelivery', 'synthetic', t, [])
        self.assertIsNone(r['since_prepare_ns']['generator_received'])
        self.assertIsNone(r['intervals_ns']['verified'])
        self.assertEqual(r['total_ns'], 30)

    def test_bad_timing_rejected(self):
        for data in (dict(self.t, magi_adopt=111), dict(self.t, prepare=None),
                     dict(self.t, verified=True), dict(self.t, unknown=210)):
            with self.assertRaises(ValueError):
                summarize_turn('warm', 'synthetic', data, [])
        with self.assertRaises(ValueError):
            summarize_turn('warm', 'synthetic', self.t, [('extra', 'lookup', 10, 11)])


if __name__ == '__main__':
    unittest.main()
