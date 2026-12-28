"""Synthetic storage only. Exercise each route with a new session and a fresh store."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tests'), str(ROOT/'tools')]
import test_scoped_session as fixture
from peos_delivery import DeliveryHold, first_line
from peos_scoped_ledger import Binding, latest, stamp
from peos_short_preprocess import DurableTurnJournal, ShortPreprocessor, SyntheticAckStore

ROUTES = ('general', 'early', 'switch')
# Raw sync, local append, update calls, actual pre-read, ACK, post-ACK readback, visible label.
OK = ('VERIFIED', True, 1, 'OK', True, 'MATCH', '同期・照合済み')
CASES = {
    'normal': OK,
    'fresh_zero': OK,
    'fresh_one': OK,
    'legacy': ('READ_FAILED', True, 0, 'FAILED', False, 'NOT_RUN', 'ローカル記録・台帳形式不一致'),
    'detached': ('DISCONNECTED', True, 0, 'NOT_RUN', False, 'NOT_RUN', 'ローカル記録・未接続'),
    'permission': ('UPDATE_DENIED', True, 0, 'OK', False, 'NOT_RUN', 'ローカル記録・更新権限なし'),
    'processor': ('UNAVAILABLE', False, 0, 'NOT_RUN', False, 'NOT_RUN', '記録未実施・前処理利用不可'),
    'no_local': ('NO_LOCAL', False, 0, 'NOT_RUN', False, 'NOT_RUN', '記録未実施・ローカル保存不可'),
    'pause': ('PAUSED', False, 0, 'NOT_RUN', False, 'NOT_RUN', '前処理停止'),
    'exempt': ('EXEMPT', False, 0, 'NOT_RUN', False, 'NOT_RUN', '今回免除'),
    'missing': ('READ_FAILED', True, 0, 'FAILED', False, 'NOT_RUN', 'ローカル記録・読取失敗'),
    'wrong_snapshot': ('READ_FAILED', True, 0, 'FAILED', False, 'NOT_RUN', 'ローカル記録・保存先不一致'),
    'conflict': ('CONFLICT', True, 1, 'OK', False, 'NOT_RUN', 'ローカル記録・更新時に競合'),
    'readback_unavailable': ('ACK_ONLY', True, 1, 'OK', True, 'NOT_RUN', '同期応答あり・再取得未実施'),
    'readback_error': ('ACK_ONLY', True, 1, 'OK', True, 'FAILED', '同期応答あり・再取得失敗'),
    'missing_ack': ('ACK_MISSING', True, 1, 'OK', False, 'NOT_RUN', '既存記録を確認・保存応答なし'),
    'disconnect': ('UNKNOWN', True, 1, 'OK', False, 'NOT_RUN', 'ローカル記録・更新結果不明'),
}


def exercise(case, route, fault):
    u = fixture.ScopedTests()
    u.setUp()
    try:
        u.remote.zero_based_versions = True
        if route == 'early':
            u.s.transition(u.notice())
            u.s.boot('start', expected=1)
        else:
            u.s.boot('start', expected=0)
            u.s.boot('name', event='NAME', name='テスト', expected=1)
        if fault not in ('fresh_zero', 'fresh_one', 'legacy'):
            case.assertEqual(u.confirmed('before', '試験前の確認。')['receipt']['sync'], 'VERIFIED')
        if route == 'switch':
            u.s.transition(u.notice())
        u.s = u.open(adapter=None) if fault == 'detached' else u.open()
        if fault == 'fresh_zero':
            u.remote.saved = replace(u.remote.saved, version=0)
        if fault == 'legacy':
            u.remote.saved = replace(u.remote.saved, data=b'{"record_type":"schema"}\n')
        denied = {'permission': 'update', 'readback_unavailable': 'readback',
                  'processor': 'processor', 'no_local': 'local'}
        if fault in denied:
            u.rights.remove(denied[fault])
        if fault in ('pause', 'exempt'):
            u.s.control(u.s.resume()['version'], **({'paused': True} if fault == 'pause' else {'exempt': 'now'}))
        if fault in ('conflict', 'missing_ack', 'readback_error', 'disconnect', 'missing', 'wrong_snapshot'):
            u.remote.fault = fault
        before = u.remote.writes
        response = u.turn('now', '次の案はどう思う？', expected=u.s.resume()['version'])
        receipt = response['receipt']
        d = receipt['diagnostic']
        count = u.remote.writes - before
        case.assertEqual(response['after'], 'GENERAL' if route == 'general' else 'MOTHER')
        case.assertIs(d['write_attempted'], count == 1)
        case.assertIs(d['readback_attempted'], receipt['readback'] != 'NOT_RUN')
        if fault == 'missing_ack':
            case.assertEqual(receipt['sync_state'], 'RECONCILED')
            case.assertNotIn('ack_verified_at_jst', receipt)
        if fault == 'fresh_zero':
            case.assertEqual(receipt['version'], 1)
        summary = dict(pre=response['before'], role=response['after'], sync=receipt['sync'],
                       local=receipt['local'], write=count, read=d['actual_read'], ack=receipt['ack'],
                       readback=receipt['readback'], header=response['first_line'].split('｜')[-1])
        case.assertEqual(tuple(summary.values())[2:], CASES[fault])
        return summary
    finally:
        u.doCleanups()


class RouteMatrix(unittest.TestCase):
    pass


def route_test(route, fault):
    def test(self):
        exercise(self, route, fault)
    return test


for route in ROUTES:
    for fault in CASES:
        setattr(RouteMatrix, f'test_{route}_{fault}', route_test(route, fault))


class VersionBoundaries(unittest.TestCase):
    def setUp(self):
        self.binding = Binding('sample', 'scope', 'test', 'fixture')
        self.store = fixture.Storage(self.binding)

    def test_exact_host_metadata_only(self):
        b, a = self.binding, self.store
        a.saved = replace(a.saved, version=0)
        with self.assertRaises(ValueError):
            latest(a, b, None)
        for flag in (None, False, 1, 'true', 'yes'):
            a.zero_based_versions = flag
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                latest(a, b, None)
        a.zero_based_versions = True
        self.assertEqual(latest(a, b, None), (a.saved, []))
        for version in (False, True, None, -1, 0.0, 1.0, '0'):
            a.saved = replace(a.saved, version=version)
            with self.subTest(version=version), self.assertRaises(ValueError):
                latest(a, b, None)
        a.zero_based_versions = False
        a.saved = replace(a.saved, version=1)
        self.assertEqual(latest(a, b, None), (a.saved, []))

    def test_rollback_and_changed_head(self):
        b, a = self.binding, self.store
        a.zero_based_versions = True
        floor = stamp(a.saved)
        a.saved = replace(a.saved, version=0)
        with self.assertRaisesRegex(ValueError, 'stale'):
            latest(a, b, floor)
        for invalid in ({}, dict(floor, version=False), dict(floor, version=0, file_id='other'),
                        dict(floor, version=0, size=True), dict(floor, version=0, digest='changed')):
            with self.subTest(floor=invalid), self.assertRaises(ValueError):
                latest(a, b, invalid)
        with self.assertRaises(ValueError):
            latest(a, replace(b, principal='other'), None)

    def test_stale_after_verified_write(self):
        u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.remote.zero_based_versions = True
        old = replace(u.remote.saved, version=0)
        u.remote.saved = old
        u.confirmed('first')
        u.remote.saved = old
        u.s = u.open()
        out = u.turn('next')
        self.assertEqual(out['receipt']['diagnostic']['read_failure'], 'STALE')
        self.assertIn('古い版', out['first_line'])
        self.assertEqual(u.remote.writes, 1)

    def test_true_cannot_verify_version_one(self):
        u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.remote.zero_based_versions = True
        u.remote.saved = replace(u.remote.saved, version=0)
        read = u.remote.read
        def boolean_read(version=None, file_id=None):
            value = read(version, file_id)
            return value if version is None else replace(value, version=True)
        u.remote.read = boolean_read
        result = u.turn()
        r = result['receipt']
        self.assertEqual((r['sync'], r['ack'], r['readback']), ('MISMATCH', True, 'MISMATCH'))
        self.assertNotIn('照合済み', result['first_line'])
        with self.assertRaises(DeliveryHold):
            first_line(dict(r, version=True), False)

    def test_crash_recovery_zero_origin_no_retry(self):
        u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.remote.zero_based_versions = True
        u.remote.saved = replace(u.remote.saved, version=0)
        u.remote.fault = 'crash'
        with self.assertRaises(KeyboardInterrupt):
            u.turn('target')
        u.remote.fault = ''
        u.s = u.open()
        r = u.turn('target')['receipt']
        self.assertEqual((r['sync'], r['sync_state'], r['ack'], u.remote.writes),
                         ('ALREADY_PRESENT', 'RECONCILED', False, 1))
        self.assertFalse(r['diagnostic']['write_attempted'])

    def test_short_guard_and_cached_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = DurableTurnJournal(Path(directory)/'synthetic.jsonl')
            adapter = SyntheticAckStore('demo')
            driver = ShortPreprocessor(journal, adapter, 'demo', 0)
            adapter.zero_based_versions = 1
            self.assertFalse(driver.dispatch('t', 'synthetic', [])['write_attempted'])
            adapter.zero_based_versions = True
            r = driver.dispatch('t', 'synthetic', [])
            self.assertEqual(r['preprocessing_receipt']['readback_state'], 'NOT_RUN')
            self.assertTrue(r['write_attempted'])
            self.assertFalse(driver.dispatch('t', 'synthetic', [])['write_attempted'])
            driver.version = 2
            stale = driver.dispatch('t', 'synthetic', [])
            self.assertEqual((stale['status'], driver.version, len(adapter.sync_calls)), ('DEGRADED', 2, 1))


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
