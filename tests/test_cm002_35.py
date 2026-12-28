"""CM-002 capture receipts, using only synthetic data and the public audit API."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from peos_cm002 import audit


def line(value):
    return (json.dumps(value, ensure_ascii=False) + '\r\n').encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clock(sec):
    return f'2020-01-01T00:00:{sec:02d}.000001+09:00'


class CaptureClock(unittest.TestCase):
    def setUp(self):
        self.before = line({'record_type': 'event'})
        self.source = dict(conversation_id='demo', ledger_seq=31, turn_id='a',
                           user_turn_observed_at_jst=clock(1), ledger_appended_at_jst=clock(2))
        self.prefix = self.before + line(self.source)
        self.receipt = dict(self.source, append=True, local_persisted_at_jst=clock(3),
                            bytes=len(self.prefix), sha256=digest(self.prefix),
                            prior_bytes=len(self.before), prior_sha256=digest(self.before),
                            expected_current_version=5, version=6, ack=True, ack_verified_at_jst=clock(4),
                            readback_state='NOT_RUN', same_process=True, same_turn=True, monotonic_unit='ns',
                            clock_source='synthetic', monotonic_clock='time.monotonic_ns',
                            preprocess_completed_at_jst=clock(6), preprocess_complete_monotonic_ns=100,
                            display_capture_begin_monotonic_ns=110, display_capture_end_monotonic_ns=120,
                            response_started_at_jst=clock(7), header='**2020-01-01 00:00:07 JST**｜合成例')
        self.final = dict(conversation_id='demo', in_reply_to_ledger_seq=31, in_reply_to_turn_id='a',
                          status='FULL', source='VISIBLE_CONVERSATION_FINAL', captured_at_jst=clock(8))
        self.set_body(self.receipt['header'] + '\n\n本文')
        self.carrier = dict(conversation_id='demo', ledger_seq=39, turn_id='b', ledger_appended_at_jst=clock(9),
                            previous_preprocessing_receipt=self.receipt, previous_assistant_final=self.final)

    def set_body(self, body):
        self.final.update(assistant_verbatim=body, sha256_utf8=digest(body.encode()))

    def review(self, strict=True):
        other = line({'conversation_id': 'other', 'ledger_seq': 32, 'turn_id': 'c'})
        return audit(self.prefix + other + line(self.carrier), 31, 7, strict_scope=strict)

    def expect(self, verdict, sync='ACK_ONLY', strict=True):
        result = self.review(strict)
        self.assertEqual((result['verdict'], result['sync']), (verdict, sync), result)

    def test_bound_ack_without_readback(self):
        self.expect('PASS')
        result = self.review()
        self.assertEqual(result['begin_delta_ns'], 10)
        self.assertEqual(result['final_row'], 39)
        self.assertTrue(result['clock_scope_recorded'])
        self.receipt.pop('prior_bytes')
        self.receipt.pop('prior_sha256')
        self.expect('PASS')

    def test_readback_requires_both_time_and_digest(self):
        self.receipt.update(readback_state='VERIFIED', readback_sha256=digest(self.prefix))
        self.expect('HOLD', 'UNKNOWN')
        self.receipt.update(readback_verified_at_jst=clock(5))
        self.expect('PASS', 'VERIFIED')
        self.receipt.update(readback_sha256='0' * 64)
        self.expect('HOLD', 'BAD')

    def test_late_readback(self):
        self.receipt.update(readback_state='VERIFIED', readback_verified_at_jst=clock(8),
                            readback_sha256=digest(self.prefix))
        self.expect('FAIL', 'VERIFIED')

    def test_local_prefix_consistency(self):
        for key, value in [('bytes', 1), ('sha256', '0' * 64), ('prior_bytes', 1), ('prior_sha256', '0' * 64),
                           ('expected_current_version', 6), ('local_persisted_at_jst', clock(5)),
                           ('local_commit_at_jst', clock(4)), ('readback_sha256', digest(self.prefix))]:
            with self.subTest(key=key):
                self.carrier['previous_preprocessing_receipt'] = dict(self.receipt, **{key: value})
                self.expect('HOLD', 'BAD')
        self.carrier['previous_preprocessing_receipt'] = self.receipt
        self.prefix = self.prefix.replace(b'event', b'other')
        self.expect('HOLD', 'BAD')

    def test_scope_cannot_be_inferred(self):
        for key in ('same_process', 'same_turn'):
            for invalid in (False, 1, 'true', None):
                with self.subTest(key=key, value=invalid):
                    receipt = dict(self.receipt, **{key: invalid})
                    if invalid is None:
                        receipt.pop(key)
                    self.carrier['previous_preprocessing_receipt'] = receipt
                    self.expect('HOLD', strict=False)
                    self.expect('HOLD')

    def test_scope_conflict_or_bad_monotonic_source(self):
        for change in (dict(clock_scope='other'), dict(monotonic_clock='other'), dict(monotonic_unit='ms'),
                       dict(response_started_at_jst_iso=clock(1)), dict(preprocessing_completed_mono_ns=99),
                       dict(response_clock_read_begin_monotonic_ns=110.0)):
            with self.subTest(change=change):
                self.carrier['previous_preprocessing_receipt'] = dict(self.receipt, **change)
                self.expect('HOLD', strict=False)

    def test_clock_interval(self):
        self.receipt.update(display_capture_begin_monotonic_ns=100)
        self.expect('HOLD')
        self.receipt.update(display_capture_begin_monotonic_ns=80, display_capture_end_monotonic_ns=90)
        self.expect('FAIL')
        self.receipt.update(display_capture_begin_monotonic_ns=110, display_capture_end_monotonic_ns=120,
                            preprocess_completed_at_jst=clock(8))
        self.expect('FAIL')

    def test_no_substitution_for_final(self):
        self.carrier.pop('previous_assistant_final')
        self.expect('HOLD')
        self.assertFalse(self.review()['direct_final'])
        self.assertEqual(audit(self.prefix, 31, 6)['verdict'], 'HOLD')

    def test_receipt_identity(self):
        for key in ('conversation_id', 'turn_id', 'ledger_seq'):
            with self.subTest(key=key):
                receipt = dict(self.receipt)
                receipt.pop(key)
                self.carrier['previous_preprocessing_receipt'] = receipt
                self.expect('HOLD', 'UNKNOWN')

    def test_wrong_final_or_hash(self):
        for change in (dict(in_reply_to_ledger_seq=8), dict(in_reply_to_turn_id='other'),
                       dict(conversation_id='other'), dict(sha256_utf8='0' * 64),
                       dict(captured_at_jst=clock(6)), dict(source='TRANSCRIPT')):
            with self.subTest(change=change):
                self.carrier['previous_assistant_final'] = dict(self.final, **change)
                self.expect('HOLD')

    def test_header_requires_independent_timestamp(self):
        self.receipt['header'] += '※'
        self.expect('HOLD')
        self.receipt['header'] = '**2020-01-01 00:00:08 JST**'
        self.set_body(self.receipt['header'])
        self.expect('FAIL')
        self.set_body('本文のみ')
        self.expect('FAIL')

    def test_conflicting_source_alias(self):
        self.prefix = self.before + line(dict(self.source, seq=12))
        self.receipt.update(bytes=len(self.prefix), sha256=digest(self.prefix))
        self.expect('HOLD', 'UNKNOWN')


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
