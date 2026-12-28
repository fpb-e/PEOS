"""Invented records for the public evidence checks. All inputs stay in memory."""
from pathlib import Path
import sys
import unittest
from dataclasses import replace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from peos_release_checks import (Resources, Outcome, answer_key, first_check,
                                  first_display, notification, join_status)


class CheckBoundaries(unittest.TestCase):
    def setUp(self):
        self.machine = Resources(8, 3, 2.5, 8192, 4096, 6144, 2048)
        self.display = dict(started=True, received=b'leaf', first=b'leaf',
                            stored=b'leaf', input_after_start=True, complete_audit=True)
        self.control = dict(generation_current=True, outside_record=True,
                            right_taken=False, same_receipt=False)
        self.key = ('demo', 1, 'turn-a')
        self.row = dict(conversation='demo', sequence=1, turn='turn-a')
        self.reply = dict(self.row, body='abc\ntext')
        self.receipt = dict(self.row, checked=True, header='abc')

    def test_preserve_ids(self):
        self.assertEqual(len(set(answer_key(i,0) for i in [3,'3','３','03'])),4)
        self.assertLess(answer_key(3,1),answer_key('3',0))

    def test_boolean_cannot_alias_identifier(self):
        for x in [True,False,1.0,None,' ']:
            with self.subTest(x=x),self.assertRaises(ValueError):
                answer_key(x,0)

    def test_capacity_errors_do_not_call_external_review(self):
        query = Mock(return_value=True)
        for diff in [dict(logical=1),dict(free=9000),dict(used=-1),dict(used=6200),
                     dict(cpu_quota=float('nan')),dict(memory_limit=None),dict(memory=True)]:
            result = first_check(replace(self.machine,**diff), measured_input=30, reserve=2,
                                 window=32, approved=query, consumed=False)
            self.assertEqual(result,Outcome.HOLD)
        query.assert_not_called()

    def test_explicit_unbounded(self):
        self.assertTrue(replace(self.machine,memory_limit='unbounded').consistent())

    def test_exact_capacity(self):
        query = Mock(return_value=True)
        args = dict(measured_input=30,reserve=2,approved=query,consumed=False)
        self.assertEqual(first_check(self.machine,window=32,**args),Outcome.ELIGIBLE)
        self.assertEqual(first_check(self.machine,window=31,**args),Outcome.HOLD)
        query.assert_called_once_with()

    def test_uncertain_slot(self):
        for state in [True,None,0]:
            self.assertEqual(first_check(self.machine, measured_input=1,reserve=1,
                window=8,approved=self.fail,consumed=state),Outcome.LOOKUP)

    def test_ordering(self):
        self.assertEqual(first_display(**self.display),Outcome.VERIFIED)
        for k in ['started','input_after_start','complete_audit']:
            self.assertEqual(first_display(**dict(self.display,**{k:False})),Outcome.HOLD)

    def test_later_repair_not_substituted(self):
        self.assertEqual(first_display(**dict(self.display,first=b'leap')),Outcome.HOLD)

    def test_received_while_suspended(self):
        args = dict(self.control,generation_current=False,right_taken=True,same_receipt=True)
        self.assertEqual(notification(**args),Outcome.ACK)

    def test_missing_outside_record_blocks_new_right(self):
        self.assertEqual(notification(**dict(self.control,outside_record=None)),Outcome.HOLD)
        self.assertEqual(notification(**self.control),Outcome.ELIGIBLE)

    def test_ambiguous_result(self):
        for state in (None,True):
            self.assertEqual(notification(**dict(self.control,right_taken=state)),Outcome.LOOKUP)

    def test_receipt_and_reply_can_arrive_separately(self):
        self.assertEqual(join_status(self.reply,None,self.key,'abc'),
                         dict(final=True,receipt=False,header=None))
        self.assertEqual(join_status(None,self.receipt,self.key,'abc'),
                         dict(final=False,receipt=True,header=None))

    def test_header_is_not_normalized(self):
        self.assertTrue(join_status(self.reply,self.receipt,self.key,'abc')['header'])
        self.assertFalse(join_status(dict(self.reply,body='abc \ntext'),self.receipt,
                                     self.key,'abc')['header'])

    def test_scope_is_exact(self):
        for change in (dict(sequence=True),dict(conversation='other'),dict(turn='turn-b')):
            self.assertFalse(join_status(self.reply,dict(self.receipt,**change),
                                         self.key,'abc')['receipt'])

