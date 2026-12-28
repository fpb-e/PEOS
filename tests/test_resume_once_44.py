"""Independent checks for the opt-in coordinated recovery path, with synthetic sessions."""
import unittest
from dataclasses import replace
from unittest.mock import patch
import test_scoped_session as f
from peos_clock_receipt import wall
from peos_reply_evidence import visible_reply
from peos_endpoint_resume import recover, ticket
from peos_ordered_resume import resume_ordered
from peos_resume_coordinator import (Broker,job_key,deliver_once,resume_once,reconcile_once,
                                      recover_prepared,intent)


class Receiver:
    def __init__(self):
        self.receipt=None
        self.calls=0
        self.queries=0
    def accept(self,key,body,sha256):
        self.calls+=1
        if f.digest(body.encode()) != sha256:raise ValueError()
        self.receipt=dict(key=key,sha256=sha256)
        return self.receipt
    def lookup(self,key):
        self.queries+=1
        return self.receipt


class Coordinated(unittest.TestCase):
    def setUp(self):
        u=self.u=f.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        u.rights.update(('integrate_late','final_history'))
        u.s.boot('start',expected=0)
        u.s.boot('name',event='NAME',name='試験',expected=1)
        u.turn('a','水曜の案。',kind='OLD_PROPOSAL')
        u.s.transition(u.notice())
        r=u.turn('b','金曜に訂正。',kind='CORRECTION')
        event=dict(target=ticket(u.s,'b'),phase='FINAL_COMMITTED',message_id='b',
                   reply=visible_reply(r['receipt'],'金曜へ。',wall()))
        class Host:
            binding=u.binding
            def lookup(self,k):return [event] if k==event['target'] else []
        u.s.confirm('a','水曜の案を確認。')
        self.assertEqual(recover(u.s,'b',Host())['status'],'ARCHIVED_LATE')
        with self.assertRaisesRegex(ValueError,'ambiguous history position'):
            u.turn('c','送信は保留。',kind='HOLD')
        u.rights.update(('order_finals','coordinate_resume'))
        u.seen.clear()
        self.s=u.s=u.open()
        self.broker=Broker(u.db.parent/'authority.sqlite')
        self.key=job_key(self.s,'c')
        self.sink=Receiver()
        self.writes=u.remote.writes

    def tearDown(self):
        self.assertEqual(self.u.remote.writes,self.writes)

    def run_once(self,**kw):
        kw.setdefault('generator',self.u.respond)
        kw.setdefault('inspect',f.accepted)
        kw.setdefault('reviewer',f.evaluate)
        return resume_once(self.s,self.broker,**kw)['status']

    def deliver(self):
        return deliver_once(self.s,self.broker,self.key,self.sink)['status']

    def test_prepare_then_delivery(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.assertEqual(self.sink.calls,0)
        self.assertEqual(self.deliver(),'DELIVERED')
        self.assertEqual(self.deliver(),'DONE')
        self.assertEqual(self.run_once(),'IDLE')
        self.assertEqual((len(self.u.seen),self.sink.calls),(1,1))
        with self.s.transaction(readonly=True) as db:
            sent=self.s.load(db)['sent']['c']
            self.assertIsNone(sent['observed'])
            self.assertEqual(sent['report']['final_observation'],'PENDING')

    def test_unavailable_authority(self):
        self.broker.path.unlink()
        self.assertEqual(self.run_once(),'HELD')
        self.assertFalse(self.u.seen)
        self.assertFalse(self.broker.path.exists())

    def test_no_private_fallback(self):
        with self.assertRaises(ValueError):
            resume_ordered(self.s,generator=self.u.respond,inspect=f.accepted)
        with self.assertRaises(ValueError):
            self.u.turn('c','送信は保留。',kind='HOLD')
        self.assertFalse(self.u.seen)

    def test_grant_absent(self):
        for grant in ('coordinate_resume','final_history','history','read','order_finals','integrate_late'):
            self.u.rights.remove(grant)
            self.assertEqual(self.run_once(),'HELD')
            self.u.rights.add(grant)
        self.assertEqual(self.broker.status(self.key),{})
        self.assertFalse(self.u.seen)

    def test_no_second_generation_after_candidate_failure(self):
        def broken(ctx,errors):
            self.u.seen.append(ctx)
            return {}
        self.assertEqual(self.run_once(generator=broken),'HELD')
        self.assertEqual(self.run_once(),'BUSY')
        self.assertEqual(len(self.u.seen),1)

    def test_history_change_in_generation(self):
        def correct(ctx,errors):
            self.s.correct(self.s.resume()['version'],'plan','火曜へ。')
            return self.u.respond(ctx,errors)
        self.assertEqual(self.run_once(generator=correct),'HELD')
        self.assertEqual(len(self.u.seen),1)
        self.assertEqual(self.run_once(),'HELD')
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_permission_lost_in_generation(self):
        def revoke(ctx,errors):
            self.u.rights.discard('coordinate_resume')
            return self.u.respond(ctx,errors)
        self.assertEqual(self.run_once(generator=revoke),'HELD')
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_prepared_but_stale(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.s.correct(self.s.resume()['version'],'plan','金曜を撤回。')
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_permission_loss_after_stage(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.u.rights.remove('order_finals')
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_wrong_destination(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.u.remote.binding=replace(self.u.binding,stable_id='other')
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_partial_receipt(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.sink.accept=lambda *args:dict(key=self.key)
        self.assertEqual(self.deliver(),'HELD')
        self.sink.receipt=dict(key=self.key,sha256='wrong')
        self.assertEqual(reconcile_once(self.s,self.broker,self.key,self.sink)['status'],'HELD')
        self.assertEqual(self.broker.status(self.key)['phase'],'IN_FLIGHT')

    def test_ack_loss_requires_lookup(self):
        self.assertEqual(self.run_once(),'PREPARED')
        accept=self.sink.accept
        def lost(*args):
            accept(*args)
            raise OSError()
        self.sink.accept=lost
        self.assertEqual(self.deliver(),'HELD')
        self.assertEqual(self.deliver(),'HELD')
        self.assertEqual(reconcile_once(self.s,self.broker,self.key,self.sink)['status'],'DELIVERED')
        self.assertEqual((self.sink.calls,self.sink.queries),(1,1))

    def test_recovered_preparation_never_reopens_completed(self):
        self.assertEqual(self.run_once(),'PREPARED')
        self.assertEqual(self.deliver(),'DELIVERED')
        self.assertEqual(recover_prepared(self.s,self.broker,self.key)['status'],'HELD')
        self.assertEqual(self.deliver(),'DONE')
        self.assertEqual(self.sink.calls,1)

    def test_conflicting_identity(self):
        self.broker.claim(self.key,'different','c')
        self.assertEqual(self.run_once(),'HELD')
        self.assertFalse(self.u.seen)

    def test_replacement_fences_expired_worker(self):
        with patch('peos_resume_coordinator.time.time',return_value=100):
            old=self.broker.claim(self.key,'test','c')
        with patch('peos_resume_coordinator.time.time',return_value=200):
            second=self.broker.claim(self.key,'test','c')
            self.assertEqual(second['generation'],2)
            self.assertFalse(self.broker.start(self.key,old['token']))
            self.assertTrue(self.broker.start(self.key,second['token']))
        self.assertFalse(self.broker.stage(self.key,old['token'],'test','proof','value'))
        self.assertEqual(self.broker.claim(self.key,'test','c')['status'],'BUSY')

    def test_local_replica_does_not_create_new_key(self):
        other=self.u.open(binding=replace(self.u.binding,local_id='other'))
        self.assertEqual(job_key(other,'c'),self.key)
        for field in ('stable_id','principal','namespace'):
            different=self.u.open(binding=replace(self.u.binding,**{field:'other'}))
            self.assertNotEqual(job_key(different,'c'),self.key)
        self.assertNotEqual(job_key(self.u.open('another'),'c'),self.key)
        self.assertNotEqual(job_key(self.s,'d'),self.key)

    def test_tampered_prepared_response(self):
        self.assertEqual(self.run_once(),'PREPARED')
        with self.s.transaction() as db:
            live=self.s.load(db)
            live['sent']['c']['report']['prepared_response']='差替え。'
            self.s.save(db,live)
        self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)

    def test_receiver_not_called_if_broker_unreachable(self):
        self.assertEqual(self.run_once(),'PREPARED')
        with patch.object(self.broker,'issue',side_effect=OSError()):
            self.assertEqual(self.deliver(),'HELD')
        self.assertFalse(self.sink.calls)
        self.assertEqual(self.deliver(),'DELIVERED')

if __name__=='__main__':unittest.main()

# Run with unittest discovery from the package root.
