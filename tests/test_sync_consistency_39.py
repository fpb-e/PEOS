"""Known ACK labels must not deny a verified readback on a stand-alone body line."""
from pathlib import Path
import sys
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools')]
import test_sync_claims_36 as cases
import test_scoped_session as scoped
from peos_generation import received
from peos_turn_closure import ready

LABELS=('同期応答あり・再取得未実施','同期済・再取得未実施','台帳同期済（ACK・再取得未確認）')
CHECKED='台帳同期済・再取得照合済'

class SyncConsistency(unittest.TestCase):
    def setUp(self):
        self.f=cases.CaptureClaims()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_same_claim_at_both_positions(self):
        for label in LABELS:
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    ready(*self.f.args,self.f.label(label))
                for body in (label,'- **'+label+'**。'):
                    with self.assertRaisesRegex(ValueError,'already confirms readback'):
                        ready(*self.f.args,self.f.label(CHECKED,body))

    def test_ack_not_run(self):
        r=self.f.r
        r.update(readback_state='NOT_RUN')
        del r['readback_sha256'],r['readback_verified_at_jst']
        for label in LABELS:
            with self.subTest(label=label):
                result=ready(*self.f.args,self.f.label(label,label))
                self.assertEqual(result['sync'],'ACK_ONLY')
        with self.assertRaises(ValueError):
            ready(*self.f.args,self.f.label('保存応答あり',CHECKED))

    def test_quotes_code_and_true_partial_claims(self):
        for body in ('「'+LABELS[0]+'」','> '+LABELS[1],'~~~text\n'+LABELS[2]+'\n~~~',
                     '保存応答あり','同期済',CHECKED):
            with self.subTest(body=body):
                self.assertEqual(ready(*self.f.args,self.f.label(CHECKED,body))['sync'],'VERIFIED')

    def test_redraft_without_second_write(self):
        for label in LABELS:
            with self.subTest(label=label):
                u=scoped.ScopedTests()
                u.setUp()
                self.addCleanup(u.doCleanups)
                u.s.transition(u.notice())
                u.s.boot('start',expected=1)
                def draft(c,errors):
                    return received(c,'今回分を確認したよ。' if errors else label)
                reply=u.confirmed('now','確認して。',generator=draft)
                self.assertEqual(reply['attempt'],2)
                self.assertEqual(u.remote.writes,1)
                self.assertNotIn(label,reply['prepared_response'])
                self.assertIn('今回分を確認したよ。',reply['prepared_response'])

if __name__=='__main__':
    unittest.main()

# Run with unittest discovery from the package root.
