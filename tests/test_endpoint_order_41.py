"""Interrupted host callback, late evidence and idempotency. All data synthetic."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_endpoint_guards_41 as f
from peos_endpoint_resume import ticket, recover, resume_pending
from peos_reply_evidence import visible_reply
from peos_clock_receipt import wall

class EndpointOrder(unittest.TestCase):
    def setUp(self):
        self.fx=f.FinalRecovery()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.u=self.fx.u
        self.src=self.fx.src
    def test_find_first_pending_then_no_second_event(self):
        self.assertEqual(resume_pending(self.u.s,self.src)['b']['status'],'RECOVERED')
        self.assertEqual(resume_pending(self.u.s,self.src),{})
        self.assertEqual(len(self.src.lookups),1)
        self.assertFalse(self.u.s.confirm('b',self.fx.observed))
        with self.assertRaises(ValueError):
            self.u.s.confirm('b','異なる確定文')
    def test_no_evidence_keeps_persisted_pending(self):
        self.src.items=[]
        old=self.fx.local()
        for i in range(2):
            self.u.s=self.u.open()
            self.assertEqual(resume_pending(self.u.s,self.src)['b']['status'],'PENDING')
            self.assertEqual(self.fx.local(),old)
    def test_late_not_inserted_under_successor(self):
        for k in ('c','d'):self.u.confirmed(k,'新しい話題。')
        old,rows=self.fx.local()
        snap=self.u.remote.saved
        self.assertEqual(resume_pending(self.u.s,self.src)['b']['status'],'ARCHIVED_LATE')
        now,more=self.fx.local()
        self.assertEqual(old['history'],now['history'])
        self.assertEqual(old['pending'],now['pending'])
        self.assertEqual(old['head'],now['head'])
        self.assertEqual(old['version'],now['version'])
        self.assertEqual(rows,more)
        self.assertEqual(now['sent']['b']['late_final'],self.fx.event['reply'])
        self.assertEqual(self.u.remote.saved,snap)
        self.assertEqual(self.fx.run_recovery(),'ALREADY')
        self.assertEqual(self.fx.local(),(now,more))
        self.u.confirmed('e','次に進んで。')
        self.assertNotIn(self.fx.observed,[h['text'] for h in self.u.seen[-1]['history']])
    def test_role_switch_while_looking_up(self):
        def switch():self.u.s.transition(self.u.notice())
        self.src.action=switch
        self.assertEqual(self.fx.run_recovery(),'ARCHIVED_LATE')
        state,_=self.fx.local()
        self.assertEqual(state['role'],'MOTHER')
        self.assertEqual(len(state['history']),1)
        self.assertEqual(state['history'][0]['role'],'GENERAL')
        self.assertEqual(state['pending'],[])
    def test_later_conflict_keeps_original(self):
        self.assertEqual(self.fx.run_recovery(),'RECOVERED')
        old=self.fx.local()
        self.src.items=[dict(self.fx.event,reply=visible_reply(self.fx.receipt,'改変',wall()))]
        self.assertEqual(self.fx.run_recovery(),'HELD')
        self.assertEqual(self.fx.local(),old)
    def test_same_message_id_not_two_turns(self):
        self.assertEqual(self.fx.run_recovery(),'RECOVERED')
        r=self.u.turn('more')
        k=ticket(self.u.s,'more')
        self.src.items=[dict(self.fx.event,target=k,reply=visible_reply(r['receipt'],'再利用',wall()))]
        old=self.fx.local()
        self.assertEqual(resume_pending(self.u.s,self.src)['more']['status'],'HELD')
        self.assertEqual(self.fx.local(),old)
    def test_failure_during_local_save_is_atomic(self):
        initial=self.fx.local()
        old=self.u.s.save
        def undo(db,state):
            old(db,state)
            raise OSError('disk error')
        self.u.s.save=undo
        self.assertEqual(self.fx.run_recovery(),'HELD')
        self.assertEqual(self.fx.local(),initial)
        self.u.s=self.u.open()
        self.assertEqual(self.fx.run_recovery(),'RECOVERED')
    def test_retry_from_host_wins_during_lookup(self):
        self.src.action=lambda:self.u.s.confirm('b','先着した確定文')
        self.assertEqual(self.fx.run_recovery(),'HELD')
        state,_=self.fx.local()
        self.assertEqual(state['sent']['b']['observed'],'先着した確定文')
        self.assertEqual(len(state['pending']),1)

# Run with unittest discovery from the package root.
