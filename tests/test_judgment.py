"""Exercise source projections and replay authored replies at the ordinary entry."""
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from peos_context_evidence import judgment_plan
from compat_magi import compat_review
from peos_division_core import DivisionRuntime, surface_violations
from peos_speaker_context import render_platform
from peos_style_policy import style_contract


class JudgmentTests(unittest.TestCase):
    def test_attributed_visible_spans_and_duplicates(self):
        admitted = dict(key='a', origin='OWNER_ADMITTED', reply_to='b', echo_of='c')
        spans = [admitted, admitted, dict(key='q', origin='QUOTED'),
                 dict(key='d', origin='OWNER_DIRECT', corrects='a'), dict(key='h', origin='HIDDEN'),
                 dict(key='g', origin='MODEL')]
        result = judgment_plan(spans)['spans']
        self.assertEqual([s['key'] for s in result if s['learn_owner_voice']], ['a','d'])
        self.assertEqual([s['key'] for s in result], ['a','q','d','g'])
        self.assertEqual((result[0]['reply_to'], result[0]['echo_of'], result[2]['corrects']), ('b','c','a'))
        with self.assertRaises(ValueError):
            judgment_plan([admitted, dict(admitted, origin='MODEL')])

    def test_private_reading_does_not_reach_external_account(self):
        runtime = DivisionRuntime(ROOT, namespace='SYNTHETIC')
        span = {'key':'p', 'origin':'ANONYMOUS', 'assume_for_reading':'usual author'}
        for audience in ['PRIVATE','EXTERNAL']:
            turn = runtime.dispatch(audience, 'same text', [], spans=[span], audience=audience)
            result = turn['decision_policy']['source_spans']['spans'][0]
            self.assertEqual('working_reading' in result, audience == 'PRIVATE')
            self.assertFalse(result['learn_owner_voice'])

    def test_counterexample_and_approval_do_not_expand(self):
        runtime = DivisionRuntime(ROOT, namespace='SYNTHETIC')
        for status in ('UNSPECIFIED', 'PLAN_APPROVED', 'DELIVERY_CONFIRMED'):
            result = runtime.dispatch('q','claim',[],claim=dict(universal_negative=True, counterexamples=1,
                                      disposition=status))['decision_policy']['claim_scope']
            self.assertTrue(result['universal_refuted'])
            self.assertEqual(result['minimum_observed'],1)
            self.assertIsNone(result['population_total'])
            self.assertIs(result['delivery_confirmed'],True if status=='DELIVERY_CONFIRMED' else None)

    def test_spelling_only_in_generated_platform_reference(self):
        for kind in ('QUOTE', 'IDENTIFIER', 'OTHER'):
            self.assertEqual(render_platform('X', reference_kind=kind),'X')
        spelling = style_contract()['judgment_resources']['platform_spelling']
        self.assertEqual(render_platform('X', reference_kind='GENERATED_PLATFORM_NAME'),spelling)

    def test_optional_contextual_mark(self):
        self.assertEqual(surface_violations('また延期だな。', tone='LIGHT_EXASPERATION'),[])
        self.assertEqual(surface_violations('また延期だな♨️', tone='LIGHT_EXASPERATION'),[])
        self.assertTrue(surface_violations('完了した♨️',tone='NEUTRAL'))
        self.assertTrue(surface_violations('休んでくれ♨️',tone='SERIOUS'))
        self.assertTrue(surface_violations('またか♨️。',tone='LIGHT_EXASPERATION'))

    def test_eight_reviewed_examples_on_normal_entry(self):
        fixture = json.loads((ROOT/'tests/fixtures/rev323_model_replay.json').read_text())
        self.assertEqual(len(fixture['cases']),8)
        for case in fixture['cases']:
            runtime = DivisionRuntime(ROOT, coordinate='FATHER', namespace='SYNTHETIC', selected_mode='FULL')
            boot = runtime.dispatch('B','PEOS起動',[],route='BOOT',boot_read_and_applied=True)
            self.assertEqual(boot['boot']['effect'],'BOOT_COMPLETE')
            for i,turn in enumerate(case['turns']):
                play = '大喜利' in turn['input'] or case['id']=='REV323-8'
                response = runtime.dispatch(str(i),turn['input'],[],lambda:turn['response'],brief_requested=play, review=compat_review)
                self.assertEqual(response['work_result'],turn['response'])
                self.assertEqual(response['decision_policy']['length'],'BRIEF_FOR_THIS_TURN' if play else 'LONG_REASONED_BY_DEFAULT')
                self.assertFalse(response['live_model_quality_verified'])
