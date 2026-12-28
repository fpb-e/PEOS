"""Ordinary host confirmations and recovered replies sharing one history."""
import unittest
import json
from dataclasses import replace
from copy import deepcopy
import test_endpoint_guards_41 as f
from peos_generation import received
from peos_scoped_ledger import digest,encode


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.fx=f.FinalRecovery()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.u=self.fx.u
        self.u.rights.update(('integrate_late','order_finals'))

    def pair(self):
        self.u.turn('c','訂正は金曜。',kind='CORRECTION')
        self.u.s.confirm('c','同じ返答。')
        self.u.s.confirm('b','同じ返答。')

    def snap(self,topic='plan'):
        s=self.u.s
        return s.snapshot(self.fx.local()[0],s.grants(),topic,'GENERAL')

    def test_identical_direct_replies(self):
        self.pair()
        self.assertEqual([r['source'] for r in self.snap()['history']],
                         ['history:1','history:4','history:2','history:3'])
        state,journal=self.fx.local()
        self.assertEqual([r['origin']['turn'] for r in state['history'][2:]],['c','b'])
        self.assertEqual([r['receipt']['turn_id'] for r in state['pending']],['c','b'])
        self.assertEqual(len(journal),2)

    def test_unanswered_older_input_not_filled(self):
        self.u.confirmed('c','新しい発言。')
        self.assertEqual([r['kind'] for r in self.snap()['history']],['CORRECTION','REQUEST','ASSISTANT'])
        self.u.s.confirm('b',self.fx.observed)
        self.assertEqual(self.snap()['history'][1]['text'],self.fx.observed)

    def test_immediate_with_host_metadata(self):
        self.fx.event['reply'].update(role='assistant',channel='final')
        self.assertEqual(self.fx.run_recovery(),'RECOVERED')
        self.u.turn('c')
        self.assertEqual(self.u.seen[-1]['history'][1]['text'],self.fx.observed)
        self.assertNotIn('recovery_reply',self.u.seen[-1]['history'][1])

    def test_duplicate_and_conflicting_direct(self):
        self.pair()
        before=self.fx.local()
        self.assertFalse(self.u.s.confirm('b','同じ返答。'))
        with self.assertRaises(ValueError):
            self.u.s.confirm('c','上書き。')
        self.assertEqual(self.fx.local(),before)

    def test_confirm_then_recover_identical(self):
        self.u.s.confirm('b',self.fx.observed)
        before=self.fx.local()
        self.assertEqual(self.fx.run_recovery(),'ALREADY')
        self.assertEqual(self.fx.local(),before)

    def test_recover_then_conflicting_direct(self):
        self.u.turn('c')
        self.assertEqual(self.fx.run_recovery(),'ARCHIVED_LATE')
        before=self.fx.local()
        with self.assertRaises(ValueError):
            self.u.s.confirm('b',self.fx.record['prepared_response'])
        self.assertEqual(self.fx.local(),before)

    def test_witness_mismatch_even_with_valid_chain(self):
        self.pair()
        raw=self.fx.local()[0]
        for field,value in [('parent',True),('seq',4),('turn','b'),('target','bad'),
                            ('evidence','bad'),('recorded','2000-01-01T00:00:00+09:00')]:
            with self.subTest(field=field):
                s=deepcopy(raw)
                s['history'][2]['origin'][field]=value
                s['head']=digest(self.u.s.key)
                for row in s['history']:s['head']=digest([s['head'],row])
                with self.u.s.transaction() as db:self.u.s.save(db,s)
                self.assertTrue(self.u.s.valid_history(s))
                with self.assertRaises(ValueError):self.snap()

    def test_modified_journal_stops_context(self):
        self.pair()
        with self.u.s.transaction() as db:
            r=json.loads(db.execute("SELECT row FROM journal WHERE tid='b'").fetchone()[0])
            r['extra']='changed'
            db.execute("UPDATE journal SET row=? WHERE tid='b'",(encode(r),))
        seen=len(self.u.seen)
        with self.assertRaises(ValueError):self.u.turn('d')
        self.assertEqual(len(self.u.seen),seen)

    def test_exact_scope(self):
        self.u.turn('c','別の話題。',topic='parcel')
        self.u.s.confirm('c','別件。')
        self.u.s.confirm('b',self.fx.observed)
        self.assertEqual([v['text'] for v in self.snap('parcel')['history']],['別の話題。','別件。'])
        self.assertEqual([v['source'] for v in self.snap()['history']],['history:1','history:4'])

    def test_ordinary_only_revocation(self):
        self.pair()
        for grant in ('order_finals','integrate_late','final_history','history','local','read'):
            with self.subTest(grant=grant):
                self.u.rights.remove(grant)
                self.assertEqual(self.snap()['history_status'],'WITHHELD')
                self.assertFalse(self.snap()['history'])
                self.u.rights.add(grant)

    def test_ordinary_only_revocation_before_repair(self):
        self.pair()
        count=[]
        def gen(ctx,errors):
            count.append(len(ctx['history']))
            if len(count)==1:
                self.u.rights.remove('order_finals')
                return {}
            return received(ctx,'再確認したよ。')
        self.u.turn('d',generator=gen)
        self.assertEqual(count,[4,0])

    def test_ordinary_mid_generation(self):
        self.u.confirmed('c','最新の訂正。',kind='CORRECTION')
        calls=[]
        def gen(ctx,errors):
            calls.append([x['source'] for x in ctx['history']])
            if len(calls)==1:self.u.s.confirm('b',self.fx.observed)
            return received(ctx,'新しい訂正を確認したよ。')
        writes=self.u.remote.writes
        result=self.u.turn('d',generator=gen)
        self.assertEqual(calls,[['history:1','history:2','history:3'],
                                ['history:1','history:4','history:2','history:3']])
        self.assertTrue(result['regenerated'])
        self.assertEqual(self.u.remote.writes,writes+1)

    def test_late_during_transport_hold(self):
        self.u.confirmed('c')
        def gen(ctx,errors):
            self.u.seen.append(ctx)
            return received(ctx,'確定原文を確認。' if ctx['history'][1]['text']==self.fx.observed else '未確認。')
        self.assertEqual(self.u.turn('d',generator=gen,route=lambda frame:replace(frame,body='別文'))['delivery'],'HELD')
        writes=self.u.remote.writes
        self.u.s.confirm('b',self.fx.observed)
        self.u.s=self.u.open()
        self.assertIn('確定原文を確認。',self.u.turn('d',generator=gen)['prepared_response'])
        self.assertEqual(self.u.remote.writes,writes)

    def test_correction_without_sent_record(self):
        self.u.s.correct(self.u.s.resume()['version'],'plan','月曜に訂正。')
        self.u.s.confirm('b',self.fx.observed)
        self.assertEqual([x['text'] for x in self.snap()['history']][-2:],[self.fx.observed,'月曜に訂正。'])

    def test_authorized_reopen_no_rewrites(self):
        self.pair()
        old=self.fx.local()
        for _ in range(3):
            self.u.s=self.u.open()
            self.assertEqual(len(self.snap()['history']),4)
        self.assertEqual(old,self.fx.local())


    def startup(self):
        from peos_ordered_resume import resume_ordered
        return resume_ordered(self.u.s,generator=self.u.respond,inspect=f.fixture.accepted,
                              reviewer=f.fixture.evaluate)

    def test_startup_ignores_idle(self):
        old=self.fx.local()
        self.assertIsNone(self.startup())
        self.assertEqual(old,self.fx.local())

    def test_startup_ignores_unrelated_incomplete(self):
        s=self.u.s
        s.begin('c','通常の入力。','plan','REQUEST',None,s.resume()['version'],f.wall())
        s.process('c')
        old=self.fx.local()
        self.assertIsNone(self.startup())
        self.assertEqual(old,self.fx.local())

    def test_startup_does_not_release_delivery_hold(self):
        self.pair()
        self.assertEqual(self.u.turn('d',route=lambda fr:replace(fr,body='別文'))['delivery'],'HELD')
        old=self.fx.local()
        self.assertIsNone(self.startup())
        self.assertEqual(old,self.fx.local())

    def test_startup_rejects_changed_active_request(self):
        s=self.u.s
        s.begin('c','元の入力。','plan','REQUEST',None,s.resume()['version'],f.wall())
        s.process('c')
        with s.transaction() as db:
            state=s.load(db)
            state['active']['question']='別の入力。'
            s.save(db,state)
        old=self.fx.local()
        with self.assertRaises(ValueError):self.startup()
        self.assertEqual(old,self.fx.local())

if __name__=='__main__':unittest.main()

# Run with unittest discovery from the package root.
