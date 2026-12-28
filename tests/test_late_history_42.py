"""Synthetic integration guards. Reuses the trusted-source fixture from trial 41."""
from dataclasses import replace
from copy import deepcopy
import unittest
import test_endpoint_guards_41 as prior
from peos_generation import received


class LateHistory(unittest.TestCase):
    def setUp(self):
        self.f = prior.FinalRecovery()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.u = self.f.u
        self.u.rights.add('integrate_late')
        self.u.confirmed('c', '金曜に訂正。', kind='CORRECTION')

    def late(self):
        self.assertEqual(self.f.run_recovery(), 'ARCHIVED_LATE')

    def view(self, topic='plan'):
        s = self.u.s
        return s.snapshot(self.f.local()[0], s.grants(), topic, 'GENERAL')

    def test_order_stable_immutable(self):
        old, journal = self.f.local()
        raw = self.view()['history']
        self.late()
        new, rows = self.f.local()
        self.assertEqual(rows, journal)
        self.assertEqual({k:v for k,v in old.items() if k!='sent'}, {k:v for k,v in new.items() if k!='sent'})
        final = dict(source='history:1:final',kind='ASSISTANT',role='GENERAL',text=self.f.observed)
        self.u.s = self.u.open()
        self.assertEqual(self.view()['history'], raw[:1]+[final]+raw[1:])
        self.assertEqual(self.f.run_recovery(),'ALREADY')
        self.assertEqual(self.f.local(), (new, rows))
        self.u.turn('d')
        self.assertEqual(self.u.seen[-1]['history'],raw[:1]+[final]+raw[1:])
        self.assertEqual(self.u.seen[-1]['past_actions'],'DATA_ONLY')

    def test_reject_stale_snapshots(self):
        s = self.u.s
        old = self.f.local()[0]
        self.late()
        with self.assertRaises(ValueError):
            s.snapshot(old,s.grants(),'plan','GENERAL')

    def test_missing_grants(self):
        self.late()
        for grant in ('read','final_history','history','integrate_late'):
            with self.subTest(grant=grant):
                self.u.rights.remove(grant)
                self.assertNotIn(self.f.observed,[x['text'] for x in self.view()['history']])
                self.u.rights.add(grant)

    def test_no_adapter_or_wrong_destination(self):
        self.late()
        self.u.s = self.u.open(adapter=None)
        self.assertNotIn(self.f.observed, [x['text'] for x in self.view()['history']])
        self.u.s = self.u.open()
        self.u.remote.binding = replace(self.u.binding, stable_id='other')
        self.assertNotIn(self.f.observed, [x['text'] for x in self.view()['history']])

    def test_topic(self):
        self.late()
        self.assertEqual(self.view('other')['history'],[])
        self.assertEqual(self.view('')['history'],[])

    def test_corrupt_records_block_context(self):
        self.late()
        u = self.u
        old = self.f.local()[0]
        for name, field, value in (
            ('late_final','assistant_verbatim','補作'),
            ('late_final','status','EXCERPT'),
            ('late_final','in_reply_to_turn_id','c'),
            ('late_final','in_reply_to_ledger_seq',True),
            ('late_final','channel','draft'),
            ('recovery','event_digest','broken'),
            ('recovery','message_id','other'),
            ('recovery','observed_at','broken'),
            ('recovery','recovered_at','2000-01-01T00:00:00+09:00'),
            ('report','confirmed_sha256','bad'),
            ('report','final_observation','MATCH'),
            ('report','recovery_scope',None),
            ('report','version',0),
        ):
            with self.subTest(field=field):
                with u.s.transaction() as db:
                    state = deepcopy(old)
                    state['sent']['b'][name][field] = value
                    u.s.save(db, state)
                with self.assertRaises(ValueError):
                    self.view()

    def test_missing_journal_prevents_delivery(self):
        self.late()
        with self.u.s.transaction() as db:
            db.execute("DELETE FROM journal WHERE tid='b'")
        calls = len(self.u.seen)
        with self.assertRaises(ValueError):
            self.u.turn('d')
        self.assertEqual(len(self.u.seen),calls)

    def test_ambiguous_host_id(self):
        self.late()
        with self.u.s.transaction() as db:
            state = self.u.s.load(db)
            state['sent']['c']['recovery'] = deepcopy(state['sent']['b']['recovery'])
            self.u.s.save(db,state)
        with self.assertRaises(ValueError):
            self.view()

    @staticmethod
    def blocked(frame):
        return replace(frame,body='配送時の置換')

    def probe(self, context, errors):
        self.u.seen.append(context)
        visible = self.f.observed in [x['text'] for x in context['history']]
        return received(context,'回収済み。金曜だよ。' if visible else '原文は未確認だよ。')

    def test_held_before_arrival_regenerated(self):
        u = self.u
        self.assertEqual(u.turn('d',generator=self.probe,route=self.blocked)['delivery'],'HELD')
        writes = u.remote.writes
        self.late()
        result = u.turn('d',generator=self.probe)
        self.assertIn('回収済み。金曜だよ。',result['prepared_response'])
        self.assertEqual(u.remote.writes,writes)

    def test_held_then_revoked(self):
        u = self.u
        self.late()
        self.assertEqual(u.turn('d',generator=self.probe,route=self.blocked)['delivery'],'HELD')
        writes = u.remote.writes
        u.rights.remove('integrate_late')
        self.assertIn('原文は未確認だよ。',u.turn('d',generator=self.probe)['prepared_response'])
        self.assertEqual(u.remote.writes,writes)

    def test_arrival_during_generation(self):
        def step(context,errors):
            if not any(x['source'].endswith(':final') for x in context['history']):
                self.late()
            return self.probe(context,errors)
        writes = self.u.remote.writes
        result = self.u.turn('d', generator=step)
        self.assertTrue(result['regenerated'])
        self.assertIn('回収済み。金曜だよ。', result['prepared_response'])
        self.assertEqual(self.u.remote.writes,writes+1)

    def test_revocation_during_generation(self):
        self.late()
        def step(context,errors):
            self.u.rights.discard('final_history')
            return self.probe(context,errors)
        result = self.u.turn('d',generator=step)
        self.assertTrue(result['regenerated'])
        self.assertIn('原文は未確認だよ。', result['prepared_response'])

    def test_revoked_before_repair(self):
        self.late()
        attempts=[]
        def step(context,errors):
            attempts.append(any(x['source'].endswith(':final') for x in context['history']))
            if len(attempts)==1:
                self.u.rights.remove('final_history')
                return {}
            return self.probe(context,errors)
        result = self.u.turn('d',generator=step)
        self.assertEqual(attempts, [True,False])
        self.assertTrue(result['regenerated'])

    def test_revoked_before_inspection(self):
        self.late()
        seen=[]
        def step(context,errors):
            self.u.rights.discard('integrate_late')
            return self.probe(context,errors)
        def inspect(context,body):
            seen.append(any(x['source'].endswith(':final') for x in context['history']))
            return prior.fixture.accepted(context,body)
        self.u.turn('d',generator=step,inspect=inspect)
        self.assertEqual(seen,[False])

    def test_revoked_in_review(self):
        self.late()
        seen=[]
        def review(context, token):
            seen.append(any(x['source'].endswith(':final') for x in context['history']))
            self.u.rights.discard('integrate_late')
            return prior.fixture.evaluate(context,token)
        def gen(context,errors):
            self.assertFalse(any(x['source'].endswith(':final') for x in context['history']))
            return self.probe(context,errors)
        self.u.turn('d','どちらが良いか比較して。',reviewer=review,generator=gen)
        self.assertEqual(seen,[True,False])

    def mixed(self,other):
        u=self.u
        u.turn('d',topic=other)
        r=u.turn('e',topic='plan')
        f=prior.visible_reply(r['receipt'],'別の記録。',prior.wall())
        event=dict(target=prior.ticket(u.s,'e'),message_id='m2',phase='FINAL_COMMITTED',reply=f)
        u.s.confirm('d','先行分の通知。')
        self.assertEqual(prior.recover(u.s,'e',prior.Source(u.binding,event))['status'],'ARCHIVED_LATE')

    def test_unrelated_direct_notification(self):
        self.mixed('other')
        rows=self.view()['history']
        self.assertEqual(rows[-1]['text'],'別の記録。')
        self.assertNotIn('先行分の通知。',[x['text'] for x in rows])

    def test_hold_ambiguous_direct_notification(self):
        self.mixed('plan')
        with self.assertRaisesRegex(ValueError,'ambiguous history position'):
            self.view()


if __name__=='__main__':
    unittest.main()

# Run with unittest discovery from the package root.
