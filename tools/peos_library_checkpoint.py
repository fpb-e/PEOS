"""Blocking mailbox used only with a trusted, authenticated Library host.

The host owns a private exchange directory per invocation and removes it on
exit. It resolves one exact name inside the bound directory, rejects duplicates,
performs version-conditional writes, and independently materializes each reply.
The disposable checkpoint cache is never an offline fallback.
"""
import json
import os
from pathlib import Path
import secrets
import stat
import time

from peos_restart import Hold, _check, _pack, _publish, _read, _sha

TIMEOUT = 600
ID = 'user.library-file-id'
VERSION = 'user.library-file-version'


def _identifier(value):
    return type(value) is str and value and value.strip() == value


class LibraryCheckpoint:
    def __init__(self, root, cache):
        io = Path(root)
        _check(io.is_absolute() and io.resolve() == io and io.is_dir()
               and not io.is_relative_to(cache.parent)
               and not cache.parent.is_relative_to(io), 'invalid Library exchange')
        info = io.stat()
        _check(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
               'private Library exchange required')
        self.io, self.cache, self.name = io, cache, cache.name
        self.directory = self.file_id = self.version = None
        self.ticket = None
        self.initial_pair = False
        self.failed = False

    def _request(self, op, payload=None, phase=None):
        key = secrets.token_hex(16)
        request = dict(id=key, op=op, name=self.name)
        req, reply = (self.io/(key+s) for s in ('.req', '.reply'))
        incoming = self.io/(key+'.in')
        _check(not os.path.lexists(incoming) and not os.path.lexists(reply),
               'reused Library exchange')
        if payload is not None:
            request.update(directory_id=self.directory, phase=phase,
                           sha256=_sha(payload), bytes=len(payload))
            output = self.io/(key+'.out')
            output.mkdir(mode=0o700)
            path = output/self.name
            _publish(path, payload, replace=False)
            if op == 'replace':
                request.update(file_id=self.file_id, version=self.version)
                for attr, value in ((ID, self.file_id), (VERSION, str(self.version))):
                    os.setxattr(path, attr, value.encode(), os.XATTR_CREATE, follow_symlinks=False)
        _publish(req, _pack(request), replace=False)
        deadline = time.monotonic() + TIMEOUT
        try:
            while not os.path.lexists(reply):
                _check(time.monotonic() < deadline, 'Library checkpoint timeout')
                time.sleep(.04)
            st = reply.lstat()
            _check(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o600
                   and st.st_size <= 65536, 'invalid Library reply file')
            try:
                result = json.loads(_read(reply))
            except ValueError as exc:
                raise Hold('invalid Library reply') from exc
        finally:
            req.unlink(missing_ok=True)
        _check(type(result) is dict and result.get('id') == key and result.get('ok') is True,
               'unconfirmed Library operation')
        directory = result.get('directory_id')
        _check(_identifier(directory) and (op == 'fetch' or self.directory == directory),
               'Library directory changed')
        if result.get('missing') is True:
            _check(op == 'fetch' and result.get('enroll') is True
                   and set(result) == {'id','ok','directory_id','missing','enroll'},
                   'explicit enrollment required')
            self.directory = directory
            return None
        fid, version = result.get('file_id'), result.get('version')
        _check(_identifier(fid) and type(version) is int and version >= 0
               and (op != 'replace' or (fid == self.file_id and version == self.version+1)),
               'Library checkpoint identity or version mismatch')
        path = result.get('path')
        _check(type(path) is str and '\x00' not in path, 'missing Library readback')
        path = Path(path)
        _check(path.is_relative_to(incoming) and path.resolve() == path and path.name == self.name,
               'independent Library readback required')
        data = _read(path, attrs={ID:fid.encode(), VERSION:str(version).encode()})
        _check(type(result.get('bytes')) is int and len(data) == result['bytes']
               and _sha(data) == result.get('sha256') and (payload is None or payload == data),
               'Library checkpoint readback mismatch')
        ticket = result.get('ticket')
        if ticket is not None:
            _check(type(ticket) is dict and set(ticket) == {'file_id','object_id','version','bytes'}
                   and _identifier(ticket['file_id']) and _identifier(ticket['object_id'])
                   and type(ticket['version']) is int and 0 <= ticket['version'] < 2**53
                   and type(ticket['bytes']) is int and 0 < ticket['bytes'] < 4096,
                   'invalid pending ticket reference')
        if self.name.endswith('.pending'):
            _check(ticket and ticket['file_id'] == fid and ticket['version'] == version
                   and ticket['bytes'] == len(data), 'different pending ticket')
        elif op == 'fetch':
            self.initial_pair = result.get('initial_pair') is True
            _check(ticket is None or ticket['file_id'] != fid, 'overlapping checkpoint and ticket')
        else:
            _check(ticket == self.ticket, 'ticket changed during checkpoint update')
        self.ticket = ticket
        self.directory, self.file_id, self.version = directory, fid, version
        return data

    def fetch(self):
        return self._request('fetch')

    def reserve(self, payload):
        """Update only the bound intent. An uncertain ACK invalidates this lease."""
        _check(not self.failed and self.ticket and len(payload) < 4096,
               'invalid pending ticket write')
        self.failed = True
        provider = LibraryCheckpoint(self.io, self.cache.with_suffix('.pending'))
        provider.directory = self.directory
        provider.file_id = self.ticket['file_id']
        provider.version = self.ticket['version']
        provider._request('replace', payload, 'PENDING')
        self.ticket = provider.ticket

    def save(self, payload, phase):
        _check(not self.failed and self.directory and (self.file_id is None) == (phase == 'READY'),
               'invalid Library checkpoint transition')
        # Vault clears this only after verifying both remote and local copies.
        # Even a caught exception must prevent any retry under this lease.
        self.failed = True
        self._request('create' if phase == 'READY' else 'replace', payload, phase)
