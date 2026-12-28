import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_cm002_35 as fx
from peos_turn_closure import ready,archive,recover
from peos_cm002 import audit

class Close(unittest.TestCase):
    def setUp(self):
        self.f=fx.CaptureClock()
        self.f.setUp()
        self.f.receipt['library_file_id']='bound'
        self.f.receipt['header']='**2020-01-01 00:00:07 JST**｜台帳31 同期済み'
        self.f.set_body(self.f.receipt['header']+'\n\n本文')
        self.args=(self.f.prefix,self.f.receipt,'bound',6)
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)

    def test_preflight_is_not_observation(self):
        result=ready(*self.args,self.f.final['assistant_verbatim'])
        self.assertFalse(result['final_observed'])
        self.assertEqual(result['sync'],'ACK_ONLY')

    def test_omission_and_duplicate_stopped(self):
        valid=self.f.final['assistant_verbatim']
        for candidate in ('本文',valid.replace('00:07','00:08'),valid.split('本文')[0]+valid):
            with self.assertRaises(ValueError):ready(*self.args,candidate)

    def test_no_clock_borrow(self):
        self.f.receipt['display_capture_end_monotonic_ns']=90
        with self.assertRaises(ValueError):ready(*self.args,self.f.final['assistant_verbatim'])

    def test_false_readback_prohibited(self):
        self.f.receipt['header']+='照合済み'
        with self.assertRaises(ValueError):ready(*self.args,self.f.receipt['header']+'\n\n本文')

    def test_restart_and_exact_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'private.sqlite'
            db=sqlite3.connect(path)
            a=archive(db,*self.args,self.f.final)
            db.close()
            db=sqlite3.connect(path)
            try:
                self.assertEqual(a,archive(db,*self.args,self.f.final))
                self.assertEqual(db.execute('SELECT count(*) FROM endpoints').fetchone()[0],1)
                row=dict(self.f.carrier,**recover(db,*self.args))
                self.assertEqual(audit(self.f.prefix+fx.line(row),31,7,strict_scope=True)['verdict'],'PASS')
            finally:db.close()

    def test_first_final_preserved_even_on_omission(self):
        self.f.set_body('実際に欠落した応答')
        self.assertFalse(archive(self.db,*self.args,self.f.final)['header_matches'])
        self.f.set_body('差し替え')
        with self.assertRaises(ValueError):archive(self.db,*self.args,self.f.final)
        row=dict(self.f.carrier,**recover(self.db,*self.args))
        self.assertEqual(audit(self.f.prefix+fx.line(row),31,7)['verdict'],'FAIL')

    def test_wrong_destination_turn_channel_source_and_hash(self):
        with self.assertRaises(ValueError):archive(self.db,*self.args[:2],'other',6,self.f.final)
        for change in (dict(in_reply_to_ledger_seq=True),dict(in_reply_to_turn_id='x'),
                       dict(conversation_id='x'),dict(sha256_utf8='0'*64),dict(channel='draft'),
                       dict(source='DRAFT'),dict(captured_at_jst=fx.clock(5))):
            with self.assertRaises(ValueError):archive(self.db,*self.args,dict(self.f.final,**change))

    def test_corrupted_pair_stops(self):
        archive(self.db,*self.args,self.f.final)
        self.db.execute("UPDATE endpoints SET p='{}'")
        with self.assertRaises(ValueError):recover(self.db,*self.args)

if __name__ == "__main__":
    unittest.main()
