"""Synthetic Library host. No real account, network, or persistent user state."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent/'tools'), str(HERE)]
import peos_library_checkpoint as bridge
from peos_restart import Hold, Vault, _pack, _publish, _sha
import test_restart_session as sessions


class LibraryCheckpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.work, self.cache, self.io = root/'work', root/'cache', root/'io'
        self.io.mkdir(mode=0o700)
        self.work.mkdir()
        (self.work/'witness').write_bytes(b'test')
        self.vault = Vault(self.cache, {'host':'test','chat':'sample'})
        self.data = self.version = None
        self.log, self.fault, self.enroll = [], '', True
        self.enterContext(patch.dict(os.environ, PEOS_LIBRARY_IO=str(self.io)))
        self.enterContext(patch.object(bridge.time, 'sleep', self.host))

    def host(self, _):
        req, = self.io.glob('*.req')
        self.assertEqual(req.stat().st_mode & 0o777, 0o600)
        q = json.loads(req.read_bytes())
        key, op, name = q['id'], q['op'], q['name']
        self.assertEqual(key, req.stem)
        self.assertRegex(name, r'^[0-9a-f]{64}\.checkpoint$')
        self.log.append(q.get('phase', op))
        result = dict(id=key, ok=True, directory_id='folder')
        if op in ('create', 'replace'):
            path = self.io/(key+'.out')/name
            raw = path.read_bytes()
            self.assertEqual((len(raw), _sha(raw), q['directory_id']),
                             (q['bytes'], q['sha256'], 'folder'))
            if op == 'create':
                self.assertIsNone(self.data)
                self.assertEqual(q['phase'], 'READY')
                self.version = 0
            else:
                self.assertEqual((q['file_id'], q['version']), ('stable', self.version))
                self.assertEqual(os.getxattr(path, bridge.VERSION), str(self.version).encode())
                self.assertEqual(os.getxattr(path, bridge.ID), b'stable')
                self.version += 1
            self.data = raw
        if self.data is None:
            result.update(missing=True, enroll=self.enroll)
        else:
            path = self.io/(key+'.in')/'PEOS'/'Runtime'/name
            raw = self.data + (b'!' if self.fault == 'bytes' else b'')
            version = self.version + int(self.fault == 'version')
            _publish(path, raw, replace=False)
            os.setxattr(path, bridge.ID, b'other' if self.fault == 'attr' else b'stable')
            os.setxattr(path, bridge.VERSION, str(version).encode())
            result.update(path=str(path), file_id='stable', version=version,
                          bytes=len(raw), sha256=_sha(raw))
            if self.fault == 'stale':
                result['path'] = str(self.cache/name)
            if self.fault == 'lost':
                result['ok'] = False
            if self.fault == 'digest':
                result['sha256'] = '0'*64
        _publish(self.io/(key+'.reply'), _pack(result), replace=False)

    def save(self, v, phase):
        return v.save(self.work, ['witness'], phase=phase, event='e', request='r', meta={})

    def ready(self):
        with self.vault.locked() as v:
            self.save(v, 'READY')
        self.enroll = False

    def test_explicit_only_and_no_downgrade(self):
        self.enroll = False
        with self.assertRaises(Hold), self.vault.locked():
            self.fail('implicit enrollment')
        self.assertFalse(list(self.cache.glob('*.checkpoint')))
        self.enroll = True
        self.ready()
        del os.environ['PEOS_LIBRARY_IO']
        with self.assertRaises(Hold), self.vault.locked():
            self.fail('offline fallback')

    def test_cold_real_session_and_duplicate(self):
        f = sessions.RestartSessionTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.enroll()
        self.enroll = False
        def cold():
            f.f.db.unlink()
            shutil.rmtree(f.f.db.parent/'durable')
        cold()
        result = f.turn('one')
        cold()
        self.assertTrue(f.session().confirm('one', result['prepared_response'])['matched'])
        cold()
        self.assertIsNone(f.turn('one'))
        self.assertEqual(f.f.remote.writes, 1)
        self.assertEqual(self.log, ['fetch','READY','fetch','PENDING','RELEASED',
                                    'fetch','COMMITTED','fetch'])

    def test_unconfirmed_replace_never_replays(self):
        for fault in ('attr','version','bytes','lost','digest','stale'):
            with self.subTest(fault=fault):
                self.data = self.version = None
                self.enroll, self.fault = True, ''
                self.ready()
                previous = self.data
                with self.vault.locked() as v:
                    self.fault = fault
                    with self.assertRaises(Hold):
                        self.save(v, 'PENDING')
                    with self.assertRaises(Hold):
                        v.require_idle()
                self.assertEqual((self.cache/(v.slot+'.checkpoint')).read_bytes(), previous)
                self.fault = ''
                with self.assertRaises(Hold), self.vault.locked():
                    self.fail('stale cache replaced')
                shutil.rmtree(self.cache)
                with self.vault.locked() as v, self.assertRaises(Hold):
                    self.assertEqual(v.head['phase'], 'PENDING')
                    v.require_idle()
                shutil.rmtree(self.cache)

    def test_private_exchange_and_no_reply(self):
        for location in ('', 'relative', str(self.cache), str(self.io.parent)):
            with patch.dict(os.environ, PEOS_LIBRARY_IO=location), self.assertRaises(Hold), self.vault.locked():
                self.fail('unsafe mailbox')
        with patch.object(bridge, 'TIMEOUT', 0), self.assertRaises(Hold), self.vault.locked():
            self.fail('no host')
        self.assertFalse(list(self.io.glob('*.req')))

    def test_cache_failure_after_provider_write_invalidates_lease(self):
        self.ready()
        with self.vault.locked() as v:
            with patch('peos_restart._publish', side_effect=OSError('full')), self.assertRaises(Hold):
                self.save(v, 'PENDING')
            self.assertEqual(self.version, 1)
            with self.assertRaises(Hold):
                self.save(v, 'PENDING')
            self.assertEqual(self.version, 1)


if __name__ == '__main__':
    unittest.main()
