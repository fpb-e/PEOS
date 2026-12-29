"""Synthetic host clock and storage. No external calls."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scoped_session as fx
from peos_call_timing import summarize, TimedLedger


class TimingTests(unittest.TestCase):
    def test_unsorted_concurrent_nested_and_adjacent(self):
        report = summarize(10, 100, [('save', 40, 65), ('readback', 65, 75),
                                     ('lookup', 20, 50), ('lookup', 25, 30)])
        self.assertEqual(report, dict(total_ns=90, wait_ns=55, outside_calls_ns=35,
                                     by_operation_ns=dict(lookup=30, save=25, readback=10)))

    def test_clock_and_labels(self):
        for span in [('save', 9, 11), ('lookup', 10, 21), ('readback', 18, 17),
                     ('save', 10, True), ('review', 11, 18)]:
            with self.subTest(span=span), self.assertRaises(ValueError):
                summarize(10, 20, [span])
        with self.assertRaises(ValueError):
            summarize(3, 2, [])

    def test_dispatch_brackets_no_payload(self):
        store = fx.Storage(fx.Binding('speaker', 'ns', 'ledger', 'stable'))
        timer = TimedLedger(store, clock=iter([0, 4, 6, 11, 24, 25, 31, 36]).__next__)
        base = timer.read()
        ack = timer.replace(base.version, b'private')
        self.assertEqual(timer.read(version=ack.version, file_id=ack.file_id), store.saved)
        report = timer.report()
        self.assertEqual(report['intervals'], (('lookup', 4, 6), ('save', 11, 24),
                                               ('readback', 25, 31)))
        self.assertEqual((report['wait_ns'], report['outside_calls_ns']), (21, 15))
        self.assertNotIn('private', str(report))
        self.assertEqual(store.writes, 1)
        self.assertEqual(timer.binding, store.binding)

    def test_error_no_retry(self):
        store = fx.Storage(fx.Binding('speaker', 'ns', 'ledger', 'stable'))
        store.fault = 'missing'
        timer = TimedLedger(store, clock=iter([10, 11, 15, 16]).__next__)
        with self.assertRaises(FileNotFoundError):
            timer.read()
        self.assertEqual(timer.report()['wait_ns'], 4)
        self.assertEqual(store.reads, 1)


if __name__ == '__main__':
    unittest.main()
