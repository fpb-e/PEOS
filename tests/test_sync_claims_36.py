"""Synthetic comparisons for an established ledger. No live access."""
import json,sys,unittest,sqlite3
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools')]
import test_cm002_35 as fx
import test_scoped_session as host
from peos_generation import received
from peos_turn_closure import ready,archive
from peos_sync_claims import status_claim,inspect_prose

class CaptureClaims(unittest.TestCase):
    def setUp(self):
        self.f=fx.CaptureClock()
        self.f.setUp()
        f=self.f
        f.source['ledger_seq']=265
        f.before=b''.join(fx.line(dict(ledger_seq=i,conversation_id='seed',turn_id=str(i))) for i in range(1,265))
        f.prefix=f.before+fx.line(f.source)
        f.final['in_reply_to_ledger_seq']=265
        self.r=f.receipt
        self.r.update(ledger_seq=265,library_file_id='demo',expected_current_version=260,version=261,
            bytes=len(f.prefix),sha256=fx.digest(f.prefix),prior_bytes=len(f.before),prior_sha256=fx.digest(f.before),
            readback_state='VERIFIED',readback_sha256=fx.digest(f.prefix),readback_verified_at_jst=fx.clock(5))
        self.args=f.prefix,self.r,'demo',261
    def label(self,label,body='回答。'):
        self.r['header']='**2020-01-01 00:00:07 JST**｜'+label
        self.f.set_body(self.r['header']+'\n\n'+body)
        return self.f.final['assistant_verbatim']
    def test_verified_cannot_say_skipped(self):
        with self.assertRaises(ValueError):ready(*self.args,self.label('台帳同期未実施'))
    def test_verified_current_only(self):
        self.assertEqual('VERIFIED',ready(*self.args,self.label('台帳同期済・再取得照合済'))['sync'])
    def test_missing_evidence_not_skipped(self):
        self.label('台帳同期未実施')
        self.assertEqual(status_claim('UNKNOWN',self.r['header'],265),'UNVERIFIED')
    def test_nonmatching_turn_and_unknown_status(self):
        for s in ['台帳264 同期済み','台帳265 書き込み省略','台帳同期済・再取得照合済、ほかも全部成功']:
            with self.assertRaises(ValueError):ready(*self.args,self.label(s))
    def test_deny_backfill_inference(self):
        for s in ['・直前の未同期３往復も補記済み','- 直前の未同期3往復も補記済み','未同期3件を追記しました。']:
            with self.assertRaises(ValueError):ready(*self.args,self.label('台帳同期済・再取得照合済',s))
    def test_archive_conflicting_original(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        self.label('台帳同期未実施')
        result=archive(db,*self.args,self.f.final)
        self.assertTrue(result['header_matches'])
        self.assertEqual('CONFLICT',result['sync_label'])
        self.assertIn('台帳同期未実施',db.execute('select p from endpoints').fetchone()[0])
    def test_keep_quote(self):
        inspect_prose('「台帳同期未実施」\n> 未同期3件を追記しました。\n```text\n台帳同期未実施\n```','VERIFIED')
    def test_history_count_requires_independent_binding(self):
        self.label('今回分は同期・照合済み（過去のローカル記録3件は同期未確認）')
        self.assertEqual(status_claim('VERIFIED',self.r['header'],265),'UNVERIFIED')
        self.assertEqual(status_claim('VERIFIED',self.r['header'],265,prior=3),'MATCH')
        self.assertEqual(status_claim('VERIFIED',self.r['header'],265,prior=2),'CONFLICT')
    def test_unknown_is_not_no_attempt(self):
        for state in ('CONFLICT','ACK_MISSING','UNKNOWN'):
            with self.assertRaises(ValueError):inspect_prose('台帳同期未実施',state)
        inspect_prose('台帳同期未実施','DISCONNECTED')
    def test_no_promotion(self):
        for state in ['UNKNOWN','DISCONNECTED','ACK_ONLY','READ_FAILED','MISMATCH']:
            with self.assertRaises(ValueError):inspect_prose('台帳同期済・再取得照合済',state)

class ScopedClaims(unittest.TestCase):
    def test_repair_once_no_repeat_write(self):
        for label in ('台帳同期未実施','• 直前の未同期3往復も補記済み'):
            u=host.ScopedTests()
            u.setUp()
            self.addCleanup(u.doCleanups)
            u.s.transition(u.notice())
            u.s.boot('start', expected=1)
            def gen(c,errors):
                return received(c,'今回の記録だけ確認したよ。' if errors else label)
            result=u.confirmed('now','確認して。',generator=gen)
            self.assertEqual(result['attempt'],2)
            self.assertEqual(u.remote.writes,1)
            self.assertNotIn(label,result['prepared_response'])

# Run with unittest discovery from the package root.
