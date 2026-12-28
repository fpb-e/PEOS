"""The public progress gate receives a host-selected scope, never inferred facts."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from peos_review_gate import review

class Bound(unittest.TestCase):
    def run_case(self,text,task='照合',status=None,implicit=None):
        read=task=='閲読'
        scope=dict(actor='会計さん' if read else '事務局',case='例会',period='今月',
                   run='一次',target='回覧' if read else '名簿',task=task)
        events=[] if not status else [dict(scope=scope,source='主催者記録',verified=True,revision=1,status=status)]
        ctx=dict(scope=scope,events=events,draft=True,omitted_target=implicit)
        r=review(text,progress=ctx)
        self.assertTrue(r['stable'])
        self.assertFalse(r['holds'])
        return r['body']

    def test_matching_underway_is_not_authorization(self):
        self.assertIn('未確認',self.run_case('今、名簿を突き合わせてるところだよ。'))

    def test_retracted_action(self):
        self.assertIn('未確認',self.run_case('事務局は名簿を突き合わせました。',status='RETRACTED'))

    def test_read_claim_with_exact_prior_target(self):
        self.assertIn('未読',self.run_case('会計さんはもう目を通したよ。','閲読','NOT_STARTED','回覧'))

    def test_send_is_not_read(self):
        self.assertIn('未確認',self.run_case('会計さんが回覧を読んだ。','閲読'))

    def test_do_not_lift_unrelated_read(self):
        for t in ['会計さんはもう目を通したよ。','別の係が回覧を読んだ。','会計さんは見積書を読んだ。']:
            self.assertEqual(self.run_case(t,'閲読','NOT_STARTED','議事録'),t)

    def test_leave_questions_reports_and_conditions(self):
        for t in ['「今、名簿を突き合わせてるところだよ。」','名簿を突き合わせているらしい。',
                  '名簿を突き合わせたら教えて。','名簿を突き合わせた？','別班が名簿を突き合わせた。']:
            self.assertEqual(self.run_case(t),t)

    def test_supported_and_reactivated(self):
        for t,task,state in [('今、名簿を突き合わせてるところだよ。','照合','IN_PROGRESS'),
                            ('名簿を突き合わせました。','照合','DONE'),
                            ('会計さんはもう目を通したよ。','閲読','DONE')]:
            self.assertEqual(self.run_case(t,task,state,'回覧'),t)

# Run with unittest discovery from the package root.
