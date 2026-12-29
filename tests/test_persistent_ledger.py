import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from peos_persistent_ledger import PersistentLedger
from peos_scoped_ledger import Binding, Conflict, encode


class Storage(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'durable'
        self.b=Binding('speaker','namespace','handle','record')
        self.raw=(encode(dict(ledger_seq=1,conversation_id='chat',turn_id='a'))+'\n').encode()
        self.writer=PersistentLedger(self.root,self.b,create=True)

    def test_fresh_reader(self):
        ack=self.writer.replace(1,self.raw)
        reader=PersistentLedger(self.root,self.b)
        self.assertEqual(reader.read(ack.version,ack.file_id).data,self.raw)
        with self.assertRaises(Conflict):reader.replace(1,self.raw)
        with self.assertRaises(ValueError):reader.replace(2,self.raw)
        with self.assertRaises(ValueError):reader.read(2,'wrong')
        with self.assertRaises(FileExistsError):PersistentLedger(self.root,self.b,create=True)
        self.assertEqual(self.writer.read().data,self.raw)

    def test_missing_and_unsafe(self):
        with self.assertRaises(ValueError):PersistentLedger(self.root,Binding('other','ns','l','s'))
        os.chmod(self.writer.file,0o644)
        with self.assertRaises(ValueError):self.writer.read()
        self.writer.file.unlink()
        with self.assertRaises(FileNotFoundError):PersistentLedger(self.root,self.b)
        self.writer.file.symlink_to(self.writer.header)
        with self.assertRaises(OSError):self.writer.read()

if __name__=='__main__':unittest.main()
