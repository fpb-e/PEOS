"""Reject broken test material without claiming a live response was graded."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from peos_next_spec_validation import rule_blocks, style_replay_errors
from peos_division_core import compile_core
from peos_response_policy import response_plan


class StyleReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads((ROOT / 'tests/fixtures/rev322_model_replay.json').read_text())
        cls.rules = rule_blocks(ROOT)

    def issues_after(self, edit):
        draft = deepcopy(self.plan)
        edit(draft)
        return style_replay_errors(ROOT, draft, self.rules)

    def test_case_marked_pass_without_live_input(self):
        issues = self.issues_after(lambda p: p['cases'][2].update(status='PASS'))
        self.assertIn('REV322_CASE_EVIDENCE:REV322-C', issues)

    def test_removed_late_turns(self):
        issues = self.issues_after(lambda p: p['cases'][5].update(input=['only one']))
        self.assertIn('REV322_LATE_TURN_COVERAGE', issues)

    def test_inherited_case_count(self):
        issues = self.issues_after(lambda p: p.update(inherited_current_cases=0))
        self.assertIn('REV322_REPLAY_COUNT', issues)

    def test_unknown_owner_rule(self):
        issues = self.issues_after(lambda p: p['cases'][0].update(rule_ids=['UNKNOWN']))
        self.assertIn('REV322_CASE_BINDING:REV322-A', issues)

    def test_missing_case(self):
        self.assertIn('REV322_REPLAY_CASE_SET', self.issues_after(lambda p: p['cases'].pop(4)))

    def test_style_contract_reaches_all_compiled_routes_and_response_plans(self):
        for route in ('FATHER', 'MOTHER', 'GENERAL'):
            with self.subTest(route=route):
                compiled = compile_core(ROOT, route)['shared_core']['speech_style']
                self.assertEqual(compiled, response_plan(coordinate=route)['speech_style'])
                self.assertEqual(set(compiled['discourse_resources']),
                                 {'vocabulary', 'inversion', 'rebuttal', 'return_to_question',
                                  'correction', 'wordplay'})
