from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from zipfile import ZipFile,ZipInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from peos_portable import deploy


class Portable(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.p=self.root/'src.zip'
        self.work=self.root/'program'

    def build(self,extra=None):
        with ZipFile(self.p,'w') as z:
            for n in ['peos_division_receive','peos_receive_audit','peos_restart_session']:
                z.writestr('tools/'+n+'.py',b'# example')
            if extra is not None:z.writestr(extra,b'data')
        return sha256(self.p.read_bytes()).hexdigest()

    def test_deploy_pin_and_warm(self):
        pin=self.build()
        self.assertTrue(deploy(self.p,self.work,pin,'division'))
        self.assertFalse(deploy(self.p,self.work,pin,'division'))
        with self.assertRaises(ValueError):deploy(self.p,self.work,'0'*64,'division')
        with self.assertRaises(ValueError):deploy(self.p,self.work,pin,'owner')
        (self.work/'tools/injected.py').touch()
        with self.assertRaises(ValueError):deploy(self.p,self.work,pin,'division')
        (self.work/'tools/injected.py').unlink()
        (self.work/'tools/peos_receive_audit.py').write_text('modified')
        with self.assertRaises(ValueError):deploy(self.p,self.work,pin,'division')

    def test_unsafe_or_stateful(self):
        link=ZipInfo('link')
        link.external_attr=0o120777 << 16
        for extra in ['session.db','runtime_state/data','../oops','/new','a/b.pyc','raw.jsonl','t.checkpoint',link]:
            with self.assertRaises(ValueError):deploy(self.p,self.work,self.build(extra),'division')
            self.assertFalse(self.work.exists())

    def test_partial_and_symlink(self):
        pin=self.build()
        self.work.mkdir(mode=0o700)
        with self.assertRaises((ValueError,OSError)):deploy(self.p,self.work,pin,'division')
        self.work.rmdir()
        self.work.symlink_to(self.root)
        with self.assertRaises(ValueError):deploy(self.p,self.work,pin,'division')

if __name__=='__main__':unittest.main()
