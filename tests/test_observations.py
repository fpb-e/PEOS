"""Synthetic checks, without source records or delivery privileges."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from peos_observations import compare_clocks, observation_status, reviewer_pair


class ClockTests(unittest.TestCase):
    def run_check(self, *offsets):
        rows = [('local', 1000 * i + delta, 1000 * i)
                for i, delta in enumerate((0,) + offsets, start=1)]
        return compare_clocks(rows, interval_limit=8, cumulative_limit=10)

    def test_transient_peak(self):
        result = self.run_check(7, 13, 6)
        self.assertEqual(result.differences, (7, 6, -7))
        self.assertEqual(result.running, (7, 13, 6))
        self.assertEqual((result.max_absolute, result.total_absolute), (13, 20))
        self.assertFalse(result.within_limits)

    def test_negative_boundary(self):
        self.assertTrue(self.run_check(-8, -10).within_limits)

    def test_independent_interval_bound(self):
        self.assertFalse(self.run_check(6, -5).within_limits)

    def test_origin(self):
        with self.assertRaises(ValueError):
            compare_clocks([('a', 0, 0), ('b', 1, 1)], interval_limit=1, cumulative_limit=1)

    def test_clock_order(self):
        with self.assertRaises(ValueError):
            self.run_check(-1200)

    def test_invalid_input(self):
        for rows in ([], [None, None], [('x', 1, 0), ('x', True, 1)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                compare_clocks(rows, interval_limit=1, cumulative_limit=1)


class PairTests(unittest.TestCase):
    def test_before_coercion(self):
        for item in ('ab', {'a': 1, 'b': 2}, {'a', 'b'}, iter('ab')):
            with self.subTest(item=item), self.assertRaises(ValueError):
                reviewer_pair(item)

    def test_normalization(self):
        with self.assertRaises(ValueError):
            reviewer_pair(('Ａ', 'a'))

    def test_preserve_order(self):
        self.assertEqual(reviewer_pair(['B', 'A']), ('B', 'A'))

    def test_invalid_key(self):
        for item in ('', ' z', '=z', 'x\nz', 3):
            with self.subTest(item=item), self.assertRaises(ValueError):
                reviewer_pair(('A', item))


class ObservationTests(unittest.TestCase):
    def classify(self, a=None, b=None, c=None, d=None, stopped=False, valid=True):
        return observation_status(accepted=a, released=b, received=c, completed=d,
                                  stopped=stopped, valid=valid)

    def test_unknown(self):
        self.assertEqual(self.classify(), "UNKNOWN")

    def test_observed_steps(self):
        for index, label in enumerate(("ACCEPTED_ONLY", "RELEASE_CONFIRMED",
                                      "OBSERVED_RECEIPT", "OBSERVED_COMPLETION"), 1):
            self.assertEqual(self.classify(*([True] * index)), label)

    def test_receipt_without_release(self):
        self.assertEqual(self.classify(True, False, True, True), "HOLD")

    def test_stop_before_completion(self):
        self.assertEqual(self.classify(True, True, True, True, stopped=True), "HOLD")

    def test_missing_status(self):
        self.assertEqual(self.classify(True, stopped=None), "HOLD")

    def test_invalidated_or_mistyped(self):
        self.assertEqual(self.classify(True, True, valid=False), "HOLD")
        self.assertEqual(self.classify(1), "HOLD")

