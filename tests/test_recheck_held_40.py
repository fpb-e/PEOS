"""Test prepared frames at the boundary of an authorized synthetic conversation."""
from dataclasses import replace
from pathlib import Path
import unittest,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_scoped_session as f
from peos_generation import received

class RecheckHeld(unittest.TestCase):
    def setUp(self):
        self.u=u=f.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.s.transition(u.notice())
        u.s.boot('start',expected=1)
        u.confirmed('old','原案',kind='OLD_PROPOSAL')
        u.s=u.open(adapter=None)
        u.confirmed('fix','訂正印あずき',kind='CORRECTION')
        self.seen=[]
        self.other=f.Storage(replace(u.binding,stable_id='different'))
    def generate(self,c,err):
        self.seen.append(c['history_status'])
        return received(c,'訂正印あずき' if c['history'] else '未確認')
    def attempt(self,route=None):
        return self.u.turn('probe',generator=self.generate,route=route)
    def hold(self):
        self.assertEqual(self.attempt(lambda f:replace(f,body='別文'))['delivery'],'HELD')
    def test_held_same(self):
        self.hold()
        self.u.s=self.u.open(adapter=None)
        self.assertIn('あずき',self.attempt()['prepared_response'])
        self.assertEqual(self.seen,['VERIFIED'])
    def test_held_retarget(self):
        self.hold()
        self.u.s=self.u.open(adapter=self.other)
        self.assertNotIn('あずき',self.attempt()['prepared_response'])
        self.assertEqual(self.seen,['VERIFIED','WITHHELD'])
        self.assertEqual((self.other.writes,self.other.reads),(0,0))
    def test_revoked_during_route(self):
        def redirect(frame):
            self.u.s.adapter=self.other
            return frame
        with self.assertRaisesRegex(ValueError,'history changed before release'):
            self.attempt(redirect)
        self.assertNotIn('あずき',self.attempt()['prepared_response'])
        self.assertEqual(self.u.remote.writes,1)
        self.assertEqual(self.other.writes,0)
    def test_no_outdated_body_on_permission_loss(self):
        self.hold()
        self.u.rights.remove('history')
        self.assertNotIn('あずき',self.attempt()['prepared_response'])
        self.assertEqual(self.seen,['VERIFIED','WITHHELD'])

if __name__ == "__main__":
    unittest.main()
