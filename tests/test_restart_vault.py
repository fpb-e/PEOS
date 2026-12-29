"""Exercise the same checkpoint writer used on both FULL paths."""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from peos_restart import Vault, Hold


class RestartStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)/'volatile'
        self.stable = self.work.parent/'durable'
        self.work.mkdir()
        self.key = dict(host='tenant-a', conversation='dialog-x')
        self.v = Vault(self.stable, self.key)
        self.db = self.work/'runtime/data.db'
        self.db.parent.mkdir()
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute('CREATE TABLE state(n INTEGER)')
            conn.execute('INSERT INTO state VALUES (3)')
        conn.close()
        (self.work/'anchor').write_bytes(b'abc')
        self.paths = ['runtime/data.db','anchor']
        with self.v.locked() as v:
            self.save(v,'READY',None,None)
        self.file, = self.stable.glob('*.checkpoint')

    def save(self,v,phase,event='A',request='one'):
        return v.save(self.work,self.paths,phase=phase,event=event,request=request,meta={'serial':3})

    def test_atomic_generation_and_older_events(self):
        with self.v.locked() as v:
            self.assertFalse(v.restore(self.work))
            self.assertEqual(v.head['generation'],1)
            self.save(v,'PENDING')
            self.save(v,'RELEASED')
            self.save(v,'COMMITTED')
            self.save(v,'PENDING','B')
            self.save(v,'COMMITTED','B')
            self.assertTrue(v.seen('A','one'))
            self.assertTrue(v.seen('B','one'))
            with self.assertRaises(Hold):
                v.seen('A','changed')
            with self.assertRaises(Hold):
                self.save(v,'PENDING')
        image = self.db.read_bytes()
        shutil.rmtree(self.work)
        with Vault(self.stable, self.key).locked() as v:
            self.assertEqual(v.head['generation'],6)
            self.assertTrue(v.restore(self.work))
            self.assertEqual(self.db.read_bytes(),image)
            self.assertEqual((self.work/'anchor').read_bytes(),b'abc')
        self.assertEqual(self.file.stat().st_mode & 0o077,0)
        self.assertEqual(self.db.stat().st_mode & 0o077,0)

    def test_conflict_or_partial_does_not_replace(self):
        with self.v.locked() as v:
            (self.work/'anchor').write_bytes(b'wrong')
            with self.assertRaises(Hold):
                v.restore(self.work)
            self.assertEqual((self.work/'anchor').read_bytes(),b'wrong')
            self.db.unlink()
            with self.assertRaises(Hold):
                v.restore(self.work)
            self.assertFalse(self.db.exists())

    def test_lost_ack_and_process_exit(self):
        code = """
import os,sys,json
sys.path.insert(0,sys.argv[1])
from peos_restart import Vault
with Vault(sys.argv[2], dict(host='tenant-a',conversation='dialog-x')).locked() as v:
    v.save(sys.argv[3], ['runtime/data.db','anchor'], phase='PENDING', event='A', request='one', meta={})
    os._exit(17)
"""
        result = subprocess.run([sys.executable,'-IB','-c',code,TOOLS,self.stable,self.work])
        self.assertEqual(result.returncode,17)
        shutil.rmtree(self.work)
        with self.v.locked() as v:
            self.assertEqual(v.head['phase'],'PENDING')
            with self.assertRaises(Hold):
                v.restore(self.work)
            with self.assertRaises(Hold):
                v.seen('A','one')
            self.assertFalse(self.work.exists())

    def test_torn_save_keeps_pending(self):
        with self.v.locked() as v:
            self.save(v,'PENDING')
            with patch('peos_restart.os.replace',side_effect=OSError('no space')),self.assertRaises(Hold):
                self.save(v,'RELEASED')
        with self.v.locked() as v:
            self.assertEqual(v.head['phase'],'PENDING')
            with self.assertRaises(Hold):
                v.require_idle()

    def test_storage_busy_and_changed_generation(self):
        with self.v.locked() as v:
            with self.assertRaises(Hold),Vault(self.stable,self.key).locked():
                self.fail('second lease')
            self.file.write_bytes(b'changed')
            with self.assertRaises(Hold):
                self.save(v,'PENDING')
            self.assertEqual(self.file.read_bytes(),b'changed')
        with self.assertRaises(Hold),self.v.locked():
            self.fail('bad snapshot')

    def test_foreign_binding_and_corrupt_image(self):
        with Vault(self.stable,dict(self.key,conversation='other')).locked() as other:
            self.assertIsNone(other.head)
            with self.assertRaises(Hold):
                other.require_idle()
        self.file.write_bytes(self.file.read_bytes()[:-1])
        shutil.rmtree(self.work)
        with self.assertRaises(Hold),self.v.locked():
            self.fail('truncated')
        self.assertFalse(self.work.exists())

    def test_links_traversal_and_sqlite_sidecars(self):
        outside = self.work.parent/'outside'
        outside.write_bytes(b'old')
        (self.work/'link').symlink_to(outside)
        with self.v.locked() as v:
            for name in ('link','../outside',str(outside),'anchor/../anchor'):
                with self.assertRaises(Hold):
                    v.save(self.work,[name],phase='PENDING',event='A',request='one',meta={})
            Path(str(self.db)+'-wal').write_bytes(b'pending')
            with self.assertRaises(Hold):
                v.restore(self.work)
            with self.assertRaises(Hold):
                self.save(v,'PENDING')
            self.assertEqual(outside.read_bytes(),b'old')
            self.assertEqual(v.head['phase'],'READY')

    def test_symlink_during_cold_start(self):
        shutil.rmtree(self.work)
        self.work.mkdir()
        (self.work/'runtime').symlink_to(self.stable)
        with self.v.locked() as v,self.assertRaises(Hold):
            v.restore(self.work)
        self.assertFalse((self.stable/'data.db').exists())
        self.assertFalse((self.work/'anchor').exists())


if __name__ == '__main__':
    unittest.main()
