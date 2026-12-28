"""Synthetic paired checks of draft review. No model trials or user records."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from peos_review_gate import review


class ScopeChecks(unittest.TestCase):
    def setUp(self):
        self.scope = dict(actor='計測班', case='観測', target='風向計', task='検査', period='今週', run='一次')
        self.progress = dict(scope=self.scope, draft=True, events=[])
        self.qty = dict(actor='培養係', target='試験区', period='今週', metric='germination')
        self.fact = dict(self.qty, source='計測票', value=12, unit='本', kind='observed', verified=True, revision=1)
        self.actual = '実績は十二本です。'
        self.subject = dict(actor='運営係', case='受付', target='夜間窓口', period='春')
        self.lineage = dict(scope=self.subject, draft=True, claims=[('夜間窓口', '無料')], events=[])
        self.fee = dict(scope=self.subject, subject='夜間窓口', predicate='無料', source='通達',
                        verified=True, proof='合成資料', revision=1, state='CONFIRMED')
        self.summary = dict(scope=dict(actor='試作班', target='避雷器', revision='A',
                                       environment='風洞', period='秋'), events=[])

    def numbers(self, text, facts=(), **extra):
        result = review(text, numbers=dict(self.qty, facts=facts, **extra))
        self.assertEqual(text, result['body'])
        self.assertTrue(result['stable'])
        return [h['old'] for h in result['holds']]

    def test_completion(self):
        self.assertIn('未確認', review('風向計の検査が済みました。', progress=self.progress)['body'])

    def test_in_progress(self):
        self.assertIn('未確認', review('風向計の検査に取りかかっています。', progress=self.progress)['body'])

    def test_other_team(self):
        text = '保守班で、風向計を検査中。'
        self.assertEqual(text, review(text, progress=self.progress)['body'])

    def test_condition_to_conclusion(self):
        self.assertEqual(['１２本'], self.numbers('日照が続けば苗は十二本。結論、苗は１２本です。'))

    def test_report_to_conclusion(self):
        self.assertEqual(['十二本'], self.numbers('苗は12本と聞きました。つまり、苗は十二本です。'))

    def test_report_only(self):
        self.assertFalse(self.numbers('実績は十二本だそうです。'))

    def test_revocation(self):
        revoked = dict(self.fact, revision=2, revoked=True)
        revoked.pop('value')
        self.assertTrue(self.numbers(self.actual, [revoked, self.fact]))

    def test_withdrawn_state(self):
        self.assertTrue(self.numbers(self.actual, [dict(self.fact, state='WITHDRAWN')]))

    def test_conditional_state(self):
        self.assertTrue(self.numbers(self.actual, [dict(self.fact, state='CONDITIONAL')]))

    def test_downgraded_to_report(self):
        self.assertTrue(self.numbers(self.actual, [self.fact, dict(self.fact, kind='reported', revision=2)]))

    def test_tied_revocation(self):
        self.assertTrue(self.numbers(self.actual, [self.fact, dict(self.fact, revoked=True)]))

    def test_reassessed_value(self):
        self.assertFalse(self.numbers(self.actual, [dict(self.fact, value=9), dict(self.fact, revision=2)]))

    def test_fee_withdrawn(self):
        self.lineage['events'] = [self.fee, dict(self.fee, revision=2, state='WITHDRAWN')]
        self.assertIn('未確認', review('夜間窓口は料金不要です。', lineage=self.lineage)['body'])

    def test_deployment(self):
        result = review('結論、配備まで済みました。', summary=self.summary)
        self.assertIn('配備については未確認', result['body'])
        self.assertTrue(result['stable'])

    def test_passed(self):
        result = review('試験に受かりました。', summary=self.summary)
        self.assertIn('試験の合格については未確認', result['body'])

    def test_control_quote_and_question(self):
        text = '「風向計の検査が済みました」と書いてある。風向計の検査が済みましたか？'
        self.assertEqual(text, review(text, progress=self.progress)['body'])

    def test_control_authorized(self):
        self.progress['events'] = [dict(scope=self.scope, revision=1, status='DONE', source='作業票', verified=True)]
        text = '風向計の検査が済みました。'
        self.assertEqual(text, review(text, progress=self.progress)['body'])

    def test_control_conditional(self):
        self.assertFalse(self.numbers('日照が続けば苗は十二本。結論、苗は１２本の見込み。'))

    def test_control_plan(self):
        self.assertFalse(self.numbers('結論、目標は１２本です。'))

    def test_control_supported(self):
        self.assertFalse(self.numbers('苗は12本と聞きました。つまり、苗は十二本です。', [self.fact]))

    def test_control_unrelated_revocation(self):
        for change in (dict(actor='別係'), dict(source='別紙'), dict(period='先週'), dict(metric='loss')):
            with self.subTest(change=change):
                other = dict(self.fact, revoked=True, revision=2, **change)
                self.assertFalse(self.numbers(self.actual, [other, self.fact]))

    def test_control_other_actor(self):
        other = dict(start=3, end=6, actor='別係')
        self.assertTrue(self.numbers(self.actual, [self.fact], bindings=[other]))

    def test_control_fee_supported(self):
        self.lineage['events'] = [self.fee]
        text = '夜間窓口は料金不要です。'
        self.assertEqual(text, review(text, lineage=self.lineage)['body'])

    def test_control_stage_question(self):
        text = '試験に受かりましたか？'
        self.assertTrue(review(text, summary=self.summary)['body'].startswith(text))


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
