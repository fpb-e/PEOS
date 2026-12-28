"""Probe uncertain carriers and rejected supplements in a synthetic ledger."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools')]
import test_scoped_session as host
from peos_scoped_ledger import lines, encode


class CarriedPair(unittest.TestCase):
    def seed(self):
        u=host.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.s.transition(u.notice())
        u.s.boot('start',expected=1)
        u.confirmed('p','予定は水曜。',kind='OLD_PROPOSAL')
        u.remote.fault='readback'
        report=u.confirmed('q','金曜に訂正。',kind='CORRECTION')
        self.assertEqual(report['receipt']['sync'],'MISMATCH')
        u.remote.fault=''
        u.s=u.open()
        return u

    def pending(self,u):
        with u.s.transaction(readonly=True) as db:
            return [p['receipt']['turn_id'] for p in u.s.load(db)['pending']]

    def no_write(self,u,expected):
        old, attempts=u.remote.saved,u.remote.writes
        self.assertEqual(u.confirmed('r')['receipt']['sync'],expected)
        self.assertEqual((u.remote.saved,u.remote.writes),(old,attempts))
        self.assertEqual(self.pending(u),['p'])

    def test_exact_retire_one_keep_mismatch(self):
        u=self.seed()
        original=u.remote.saved.data
        self.assertEqual(self.pending(u),['p'])
        r=u.confirmed('r')
        self.assertEqual(r['receipt']['prior_local_unconfirmed'],1)
        self.assertTrue(u.remote.saved.data.startswith(original))
        self.assertNotIn('previous_assistant_final',lines(u.remote.saved.data)[-1])
        self.assertEqual(self.pending(u),['r'])
        self.assertIsNone(u.turn('r'))
        self.assertEqual(u.remote.writes,3)
        self.assertEqual([h['text'] for h in u.seen[-1]['history'] if h['kind']=='CORRECTION'],['金曜に訂正。'])

    def test_missing_half_or_disagreement_never_retires(self):
        for field in ('previous_assistant_final','previous_preprocessing_receipt'):
            for change in ('missing','different'):
                with self.subTest(field=field,change=change):
                    u=self.seed()
                    rows=lines(u.remote.saved.data)
                    if change=='missing': del rows[-1][field]
                    else: rows[-1][field]['different']=True
                    u.remote.saved=replace(u.remote.saved,data=''.join(encode(r)+'\n' for r in rows).encode())
                    self.no_write(u,'UNBOUND_SUPPLEMENT')

    def test_foreign_carrier_or_changed_content(self):
        for field in ('conversation_id','turn_id','user_verbatim'):
            with self.subTest(field=field):
                u=self.seed()
                rows=lines(u.remote.saved.data)
                rows[-1][field]='not the original'
                u.remote.saved=replace(u.remote.saved,data=''.join(encode(r)+'\n' for r in rows).encode())
                self.no_write(u,'UNBOUND_SUPPLEMENT')

    def test_wrong_destination_and_permissions_preserved(self):
        for fault,expect in [('read','DENIED'),('update','UPDATE_DENIED'),('different','WRONG_TARGET')]:
            with self.subTest(reason=fault):
                u=self.seed()
                if fault=='different':u.remote.binding=replace(u.binding,principal='other')
                else:u.rights.remove(fault)
                self.no_write(u,expect)

    def test_withheld_history_no_retirement(self):
        u=self.seed()
        u.rights.remove('history')
        r=u.confirmed('r')
        self.assertEqual(r['receipt']['sync'],'VERIFIED')
        self.assertEqual(self.pending(u),['p','r'])
        self.assertNotIn('previous_assistant_final',lines(u.remote.saved.data)[-1])
        u.rights.add('history')
        u.confirmed('s')
        self.assertEqual(self.pending(u),['r','s'])
        self.assertNotIn('previous_assistant_final',lines(u.remote.saved.data)[-1])

    def test_reserved_not_yet_submitted(self):
        u=host.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.confirmed('p')
        original=u.remote.replace
        def stop(*args):raise KeyboardInterrupt
        u.remote.replace=stop
        with self.assertRaises(KeyboardInterrupt):u.turn('q')
        u.remote.replace=original
        u.s=u.open()
        self.assertEqual(u.confirmed('q')['receipt']['sync'],'VERIFIED')
        self.assertEqual(self.pending(u),['q'])
        self.assertEqual(u.remote.writes,2)
        self.assertEqual(lines(u.remote.saved.data)[-1]['previous_assistant_final']['in_reply_to_turn_id'],'p')

if __name__ == "__main__":
    unittest.main()
