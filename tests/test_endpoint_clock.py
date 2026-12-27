"""CM-002/006. Synthetic only, no saved conversations."""
import sys, json, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'tests')]
from peos_cm002 import audit
import cm002_vectors as v

class ClockBoundary(unittest.TestCase):
    def setUp(self):
        raw,self.seq,self.version=v.synthetic()
        self.src,self.next=map(json.loads,raw.splitlines())
        self.r=self.next[v.P]
        self.a=self.next[v.F]

    def modern(self):
        for old,new in ((v.E,'preprocessing_completed_at_jst'),(v.M,'preprocessing_completed_mono_ns'),
                        (v.B,'response_clock_start_mono_ns'),(v.Z,'response_clock_end_mono_ns'),
                        (v.T,'response_started_at_jst')):
            self.r[new]=self.r.pop(old)
        self.r.pop('monotonic_source')
        self.r['monotonic_clock_source']='time.monotonic_ns'
        self.r.pop('clock_scope')
        self.r.pop('monotonic_unit')

    def text(self,body):
        self.a[v.V]=body
        self.a[v.H]=v.sha(body.encode())

    def review(self,strict=False):
        return audit(v.line(self.src)+v.line(self.next),self.seq,self.version,strict_scope=strict)

    def verify(self,outcome,order,header,sync,strict=False):
        result=self.review(strict)
        self.assertEqual(tuple(result[k]for k in ('verdict','order','header','sync')),
                         (outcome,order,header,sync),result)

    def test_modern_scope(self):
        self.modern()
        self.verify('PASS','PASS','PASS','VERIFIED')
        self.verify('HOLD','HOLD','PASS','VERIFIED',True)
        self.r['clock_scope']='same process and same turn'
        self.verify('PASS','PASS','PASS','VERIFIED',True)

    def test_deleted_header_and_no_clock(self):
        self.text('本文だけ。')
        for field in ('ack',v.A,v.T,v.E,v.B,v.M,v.Z):self.r.pop(field)
        self.verify('FAIL','HOLD','FAIL','UNKNOWN')

    def test_missing_receipt(self):
        self.next.pop(v.P)
        self.verify('HOLD','HOLD','HOLD','UNKNOWN')
        self.text('本文だけ。')
        self.verify('FAIL','HOLD','FAIL','UNKNOWN')

    def test_partial_with_missing_header(self):
        self.r['status']='PARTIAL'
        self.text('本文だけ。')
        self.verify('FAIL','HOLD','FAIL','VERIFIED')

    def test_missing_ack(self):
        self.r.pop(v.A)
        self.verify('HOLD','HOLD','PASS','UNKNOWN')

    def test_missing_readback_time(self):
        self.r.pop(v.R)
        self.verify('HOLD','HOLD','PASS','UNKNOWN')

    def test_new_shape_missing_or_bad_header(self):
        self.modern()
        for text in ('未付与','**2020-02-29 00:00 JST**','**2020-02-31 00:00:00 JST**',
                     '**2020-02-29 00:00:01 JST**','  **2020-02-29 00:00:00 JST**'):
            with self.subTest(head=text):
                self.text(text+'\n本文')
                self.verify('FAIL','PASS','FAIL','VERIFIED')
                self.verify('FAIL','HOLD','FAIL','VERIFIED',True)

    def test_new_shape_binding_checks(self):
        self.modern()
        self.text('時刻なし')
        self.a[v.H]='0'*64
        self.verify('HOLD','PASS','HOLD','VERIFIED')
        self.text('時刻なし')
        self.a['conversation_id']='other'
        self.verify('HOLD','PASS','HOLD','VERIFIED')

    def test_reconstruction_has_no_final_authority(self):
        self.modern()
        for source in ('VISIBLE_CONVERSATION_FINAL_VIA_CONTINUITY_TRANSCRIPT','VISIBLE_CONVERSATION_FINAL_QUOTED_IN_HANDOFF'):
            self.a['source']=source
            self.verify('HOLD','PASS','HOLD','VERIFIED')
        self.next.pop(v.F)
        self.r['expected_first_line']='**2020-02-29 00:00:00 JST**'
        self.verify('HOLD','PASS','HOLD','VERIFIED')

    def test_terminal_cases(self):
        self.text('')
        for state,source in [('NO_FINAL_TURN_INTERRUPTED','VISIBLE_CONVERSATION_TURN_ABORTED'),
                             ('NO_FINAL_USER_STEERING','VISIBLE_CONVERSATION')]:
            self.a.update(status=state,source=source)
            self.verify('EXEMPT','EXEMPT','EXEMPT','VERIFIED')
        self.text('既に本文がある')
        self.verify('HOLD','PASS','HOLD','VERIFIED')

    def test_scope_explicit_contradiction(self):
        self.modern()
        self.r['clock_scope']='different hosts'
        self.verify('HOLD','HOLD','PASS','VERIFIED')

    def test_alias_conflicts(self):
        self.modern()
        self.r[v.M]=50
        self.verify('HOLD','HOLD','HOLD','VERIFIED')
        self.text('なし')
        self.verify('FAIL','HOLD','FAIL','VERIFIED')

    def test_clock_interval_overlap(self):
        self.modern()
        self.r['response_clock_start_mono_ns']=self.r['preprocessing_completed_mono_ns']
        self.verify('HOLD','HOLD','PASS','VERIFIED')
        self.r.update(response_clock_start_mono_ns=1,response_clock_end_mono_ns=2)
        self.verify('FAIL','FAIL','PASS','VERIFIED')

    def test_commit_must_precede_ack(self):
        self.r['local_commit_at_jst']=v.stamp(self.r[v.A],1000)
        self.verify('HOLD','HOLD','PASS','BAD')

    def reconcile(self):
        self.r.update(sync_state='RECONCILED',ack=False,
                      reconciliation_verified_at_jst=self.r[v.A],sync_resolved_at_jst=self.r[v.R],
                      reconciliation_version=self.r['version'],reconciliation_sha256=self.r[v.D],
                      reconciliation_bytes=len(v.line(self.src)))
        for key in (v.A,v.R,v.D,'version'):self.r.pop(key)

    def test_reconciliation_without_ack(self):
        self.reconcile()
        self.verify('PASS','PASS','PASS','RECONCILED')
        self.r[v.A]=self.r['reconciliation_verified_at_jst']
        self.verify('HOLD','HOLD','PASS','BAD')

    def test_reconciliation_wrong_prefix(self):
        self.reconcile()
        self.r['reconciliation_sha256']='0'*64
        self.verify('HOLD','HOLD','PASS','BAD')
        self.text('本文')
        self.verify('FAIL','HOLD','FAIL','BAD')

    def test_reconciliation_resolved_late(self):
        self.reconcile()
        self.r['sync_resolved_at_jst']=v.stamp(self.r[v.T],34)
        self.verify('FAIL','FAIL','PASS','RECONCILED')

    def test_double_supplement(self):
        self.next['assistant_final_supplements']=[dict(self.a)]
        self.verify('PASS','PASS','PASS','VERIFIED')
        self.text('本文だけ')
        self.verify('HOLD','PASS','HOLD','VERIFIED')

    def test_late_tail(self):
        self.assertEqual(audit(v.line(self.src),self.seq,self.version-1)['verdict'],'HOLD')
        self.verify('PASS','PASS','PASS','VERIFIED')

if __name__=='__main__':
    unittest.main()

if __name__ == "__main__":
    unittest.main()
