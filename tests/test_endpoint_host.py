import json,sys,unittest,sqlite3,time,datetime,tempfile
from pathlib import Path
from dataclasses import replace
sys.path[0:0]=[str(Path(__file__).parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_scoped_session as base
from peos_endpoints import EndpointStore
from peos_cm002 import audit
from peos_clock_receipt import wall
class Recovery(unittest.TestCase):
    def setUp(self):
        self.x=x=base.ScopedTests();x.setUp()
        self.addCleanup(x.doCleanups)
        self.file=x.db.with_name('tail.db')
        self.archive=EndpointStore(self.file,x.binding)
    def test_delay(self):
        x=self.x;events=[]
        orig=x.remote.read
        def read(version=None,file_id=None):
            time.sleep(.006)
            events.append(wall())
            return orig(version,file_id)
        x.remote.read=read
        ack=x.remote.replace
        def save(*a):
            events.append(wall())
            time.sleep(.006)
            events.append(wall())
            return ack(*a)
        x.remote.replace=save
        rec=x.turn()['receipt']
        self.assertEqual(len(events),5)  # resume() also read the current head
        events=events[1:]
        observed=[events[0],rec['ledger_appended_at_jst'],rec['local_commit_at_jst'],events[1],events[2],rec['ack_verified_at_jst'],events[3],rec['readback_verified_at_jst'],rec['preprocess_completed_at_jst']]
        self.assertEqual(observed,sorted(observed))
        self.assertGreater(rec['response_clock_read_begin_monotonic_ns'],rec['preprocess_completed_monotonic_ns'])
    def test_crash(self):
        x=self.x;x.remote.fault='crash'
        with self.assertRaises(KeyboardInterrupt):x.turn()
        x.remote.fault='';x.s=x.open()
        r=x.confirmed('a')['receipt']
        self.assertFalse(r['ack'])
        self.assertNotIn('ack_verified_at_jst',r)
        self.assertNotIn('local_commit_at_jst',r)
        self.assertEqual((x.remote.writes,r['sync'],r['sync_state']),(1,'ALREADY_PRESENT','RECONCILED'))
        x.turn('b')
        out=audit(x.remote.saved.data,1,x.remote.saved.version)
        self.assertEqual((out['verdict'],out['sync']),('PASS','RECONCILED'))
    def test_reconciled(self):
        x=self.x;x.remote.fault='missing_ack'
        r=x.confirmed('a')['receipt']
        self.assertEqual((r['sync'],r['sync_state']),('ACK_MISSING','RECONCILED'))
        x.remote.fault='';x.turn('b')
        self.assertEqual(audit(x.remote.saved.data,1,x.remote.saved.version)['sync'],'RECONCILED')
    def test_absent(self):
        x=self.x;x.remote.fault='disconnect'
        r=x.turn()['receipt']
        self.assertNotIn('reconciliation_verified_at_jst',r)
        self.assertEqual(r['sync_state'],'FAILED')
    def test_archive(self):
        x=self.x;x.turn()
        self.assertEqual(x.s.archive_ends(self.archive),[])
        ack=x.s.confirm('a','確定した原文。')
        self.assertEqual(ack['final_observation'],'POST_SEND_MISMATCH')
        keys=x.s.archive_ends(self.archive)
        self.assertEqual(len(keys),1)
        store=EndpointStore(self.file,x.binding)
        self.assertEqual(x.open().archive_ends(store),keys)
        pair=store.read(x.binding,keys[0])['pair']
        self.assertEqual(pair['final']['assistant_verbatim'],'確定した原文。')
        self.assertEqual(pair['receipt'],ack['receipt'])
        self.assertEqual(x.remote.writes,1)
        x.turn('b')
        self.assertEqual(audit(x.remote.saved.data,1,x.remote.saved.version)['header'],'FAIL')
        self.assertEqual(x.s.archive_ends(self.archive),[])
    def test_denied(self):
        x=self.x;x.confirmed('a');x.rights.remove('history')
        with self.assertRaises(ValueError):x.s.archive_ends(self.archive)
        with self.assertRaises(ValueError):EndpointStore(self.file,replace(x.binding,principal='another'))
    def test_bad_tail(self):
        x=self.x;x.confirmed('a')
        keys=x.s.archive_ends(self.archive)
        with sqlite3.connect(self.file)as c:c.execute("UPDATE archive SET body='{}'")
        with self.assertRaises(ValueError):self.archive.read(x.binding,keys[0])
        with self.assertRaises(ValueError):x.s.archive_ends(self.archive)
        self.assertEqual(x.s.resume()['pending'],1)
    def test_stale(self):
        x=self.x;x.confirmed('a')
        x.remote.saved=replace(x.remote.saved,data=b'')
        with self.assertRaises(ValueError):x.s.archive_ends(self.archive)
    def test_moved_body(self):
        x=self.x;x.confirmed('a')
        a,=x.s.archive_ends(self.archive)
        x.confirmed('b')
        b,=x.s.archive_ends(self.archive)
        with sqlite3.connect(self.file)as c:
            c.execute('UPDATE archive SET (body,sha)=(SELECT body,sha FROM archive WHERE key=?) WHERE key=?',(b,a))
        with self.assertRaises(ValueError):self.archive.read(x.binding,a)
        self.assertEqual(self.archive.read(x.binding,b)['pair']['receipt']['turn_id'],'b')
    def test_reconciled_empty(self):
        from peos_delivery import first_line,DeliveryHold
        x=self.x;x.remote.fault='missing_ack'
        r=x.turn()['receipt'];r['reconciled']={}
        for k in ('sha256','bytes','version'):r.pop('reconciliation_'+k)
        with self.assertRaises(DeliveryHold):first_line(r,False)
    def test_same_version_append(self):
        from peos_scoped_ledger import latest
        x=self.x;pin=x.turn()['receipt']['verified']
        x.remote.saved=replace(x.remote.saved,data=x.remote.saved.data+b'{"ledger_seq":2,"conversation_id":"f","turn_id":"t"}\n')
        with self.assertRaises(ValueError):latest(x.remote,x.binding,pin)
    def test_failed_clock_is_not_omission(self):
        x=self.x;x.s.clock=lambda:None
        self.assertIn('取得不能',x.confirmed('a')['confirmed_first_line'])
        x.turn('b')
        self.assertEqual(audit(x.remote.saved.data,1,x.remote.saved.version)['header'],'HOLD')

if __name__ == "__main__":
    unittest.main()
