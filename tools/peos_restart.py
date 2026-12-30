"""One trusted, private checkpoint per authenticated FULL conversation.

The host supplies a persistent POSIX volume or PEOS_LIBRARY_IO and an
authenticated identity. Library mode treats the POSIX directory as a cache.
Snapshots cover quiescent SQLite files and associated witnesses as one generation.
The storage boundary is trusted, as for the ledger adapter. Checksums detect
damage. They do not authenticate a writer that controls the volume.
"""
from contextlib import contextmanager
from copy import deepcopy
import fcntl
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import zipfile


class Hold(ValueError):
    """Cannot prove continuity. Do not provision, resend or publish."""


def _check(ok, reason):
    if not ok:
        raise Hold(reason)


def _pack(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(',', ':')).encode()


def _sha(data):
    return sha256(data).hexdigest()


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _directory(path):
    target = Path(os.path.abspath(path))
    _check(target == target.resolve(), 'indirect storage path')
    missing = []
    parent = target
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    _check(parent.is_dir(), 'invalid parent')
    for folder in reversed(missing):
        folder.mkdir(mode=0o700, exist_ok=True)
        _sync(folder.parent)
    return target


def _read(path, *, attrs=None):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        before = os.fstat(f.fileno())
        _check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, 'unsafe snapshot input')
        for key, expected in (attrs or {}).items():
            _check(os.getxattr(f.fileno(), key) == expected, 'wrong checkpoint attributes')
        data = f.read()
        after = path.lstat()
        _check(os.path.samestat(before, after) and len(data) == before.st_size == after.st_size
               and before.st_ctime_ns == after.st_ctime_ns, 'concurrent file change')
        return data


def _publish(path, data, *, replace):
    _directory(path.parent)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.staging-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(name, path)
        else:
            os.link(name, path, follow_symlinks=False)
            os.unlink(name)
        _sync(path.parent)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def _member(name):
    p = Path(name)
    _check(p.parts and not p.is_absolute() and '..' not in p.parts and
           '\\' not in str(name) and '\x00' not in str(name) and p.as_posix() == str(name),
           'invalid snapshot member')
    return p.as_posix()


def _sqlite(path, data):
    if data.startswith(b'SQLite format 3\0') or path.suffix in ('.db', '.sqlite', '.sqlite3'):
        _check(data.startswith(b'SQLite format 3\0') and data[18:20] == b'\x01\x01',
               'need closed rollback-journal SQLite')
        _check(not any(os.path.lexists(str(path)+s) for s in ('-wal','-shm','-journal')),
               'unsettled SQLite file')
        db = sqlite3.connect(':memory:')
        try:
            db.deserialize(data)
            _check(db.execute('PRAGMA quick_check').fetchall() == [('ok',)], 'broken SQLite image')
        except sqlite3.Error as exc:
            raise Hold('unreadable SQLite image') from exc
        finally:
            db.close()


class Vault:
    def __init__(self, durable_directory, identity_dict):
        _check(type(identity_dict) is dict and identity_dict and durable_directory, 'missing binding')
        self.slot = _sha(_pack(['FULL_RESTART_1', identity_dict]))
        self.directory = Path(durable_directory)
        self._lock = None
        self._library = None
        self._head = None
        self._bytes = {}

    @property
    def head(self):
        self._held()
        return deepcopy(self._head)

    def _held(self):
        _check(self._lock == (os.getpid(), threading.get_ident()), 'restart lease required')
        _check(not self._library or not self._library.failed, 'unresolved Library operation')

    @contextmanager
    def locked(self):
        _check(self._lock is None, 'overlapping restart')
        folder = _directory(self.directory)
        self._file = folder/(self.slot+'.checkpoint')
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        entered = False
        try:
            fd = os.open(folder/(self.slot+'.lock'), flags, 0o600)
            with os.fdopen(fd, 'rb+') as stream:
                st = os.fstat(stream.fileno())
                _check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'invalid lease')
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._lock = (os.getpid(), threading.get_ident())
                self._open_checkpoint()
                entered = True
                yield self
        except OSError as exc:
            if entered:
                raise
            raise Hold('restart store busy or unavailable') from exc
        finally:
            self._lock = self._head = self._library = None
            self._bytes = {}

    def _open_checkpoint(self):
        marker = self._file.with_suffix('.library')
        if 'PEOS_LIBRARY_IO' not in os.environ:
            _check(not os.path.lexists(marker), 'Library host required for this cache')
            self._load()
            return
        from peos_library_checkpoint import LibraryCheckpoint
        lib = self._library = LibraryCheckpoint(os.environ['PEOS_LIBRARY_IO'], self._file)
        data = lib.fetch()
        cached = os.path.lexists(self._file)
        if data is None:
            _check(not cached and not os.path.lexists(marker), 'missing Library checkpoint')
            self._head = self._token = None
            return
        if cached:
            _check(_read(self._file) == data, 'Library checkpoint cache conflict')
        self._decode(data)
        # A distinct ticket version without a matching completed snapshot
        # is a durable stop, including after the entire work tree was lost.
        if lib.initial_pair:
            _check(lib.ticket and 'ticket' not in self._head
                   and self._head['phase'] in ('READY', 'COMMITTED'),
                   'ticket activation requires a settled checkpoint')
        else:
            _check(self._head.get('ticket') == lib.ticket, 'unresolved or changed pending ticket')
        self._bind_library()
        if not cached:
            _publish(self._file, data, replace=False)
            _check(_read(self._file) == data, 'checkpoint cache readback failed')

    def _bind_library(self):
        marker = self._file.with_suffix('.library')
        binding = _pack([self._library.directory, self._library.file_id])
        if not os.path.lexists(marker):
            _publish(marker, binding, replace=False)
        _check(_read(marker) == binding, 'Library checkpoint owner changed')

    def _load(self):
        self._bytes = {}
        self._head = self._token = None
        if not os.path.lexists(self._file):
            return
        self._decode(_read(self._file))
        _check(self._library or 'ticket' not in self._head,
               'ticket-bound checkpoint requires a Library host')

    def _decode(self, data):
        try:
            _check(len(data)>32 and sha256(data[32:]).digest()==data[:32], 'corrupt checkpoint')
            with zipfile.ZipFile(io.BytesIO(data[32:])) as z:
                h = json.loads(z.read('head'))
                _check(h['slot'] == self.slot and h['schema'] == 1 and
                       type(h['generation']) is int and h['generation'] > 0 and
                       h['phase'] in ('READY','PENDING','COMMITTED','RELEASED') and
                       type(h['seen']) is dict and h['files'] and type(h['meta']) is dict,
                       'unbound checkpoint')
                _check(z.namelist() == ['head'] + ['state/'+k for k in sorted(h['files'])],
                       'incomplete checkpoint')
                for k, sig in h['files'].items():
                    raw = z.read('state/'+_member(k))
                    _check(sig == _sha(raw), 'bad checkpoint member')
                    self._bytes[k] = raw
                self._head = h
                self._token = _sha(data)
        except (ValueError, KeyError, TypeError, zipfile.BadZipFile, RuntimeError) as exc:
            raise Hold('invalid checkpoint') from exc

    def require_idle(self):
        self._held()
        _check(self._head is not None, 'missing checkpoint')
        _check(self._head['phase'] != 'PENDING', 'unresolved write or release')
        return self.head

    def seen(self, event, request):
        self._held()
        _check(all(isinstance(x, str) and x.strip() for x in (event,request)), 'missing event binding')
        h = self.require_idle()
        if event not in h['seen']:
            return False
        _check(h['seen'][event] == request, 'event ID reused with changed request')
        return True

    def _paths(self, base_dir, names):
        base = Path(os.path.abspath(base_dir))
        _check(base.resolve() == base, 'indirect restore root')
        if self._library:
            io_dir = self._library.io
            _check(not base.is_relative_to(io_dir) and not io_dir.is_relative_to(base),
                   'Library exchange overlaps runtime')
        paths = {}
        for relative in names:
            name = _member(relative)
            p = base/name
            _check(name not in paths and p.resolve() == p and
                   not p.is_relative_to(self._file.parent) and not self._file.is_relative_to(p),
                   'overlapping or indirect state path')
            paths[name] = p
        _check(paths, 'empty checkpoint')
        return paths

    def save(self, base_dir, paths, *, phase, event, request, meta):
        self._held()
        prev = self._head
        source = prev['phase'] if prev else None
        possible = {None: ('READY',), 'READY': ('PENDING',), 'PENDING': ('RELEASED','COMMITTED'),
                    'RELEASED': ('COMMITTED','PENDING'), 'COMMITTED': ('PENDING',)}
        _check(phase in possible[source] and type(meta) is dict, 'invalid restart transition')
        seen = dict(prev['seen']) if prev else {}
        if phase == 'PENDING':
            _check(not self.seen(event, request), 'duplicate dispatch')
        elif phase != 'READY':
            _check((event,request) == (prev['event'],prev['request']), 'wrong receipt for event')
            seen[event] = request
        blobs = {}
        try:
            for name, path in self._paths(base_dir, paths).items():
                raw = _read(path)
                _sqlite(path, raw)
                blobs[name] = raw
            h = dict(schema=1, slot=self.slot, generation=prev['generation']+1 if prev else 1,
                     phase=phase, event=event, request=request, meta=meta, seen=seen,
                     files={k:_sha(b) for k,b in blobs.items()})
            if self._library and self._library.ticket:
                if phase == 'PENDING':
                    _check(blobs == self._bytes, 'pending state differs from settled checkpoint')
                    self._reserve(h)
                    return self.head
                # Both RELEASED and the subsequent host observation may advance
                # the snapshot. Bind to the exact ticket, never a version offset.
                _check(prev.get('ticket') == self._library.ticket and
                       phase in ('RELEASED','COMMITTED'), 'missing pending ticket')
                h['ticket'] = deepcopy(self._library.ticket)
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED, compresslevel=4) as z:
                z.writestr('head', _pack(h))
                for k in sorted(blobs):
                    z.writestr('state/'+k, blobs[k])
            content = data.getvalue()
            payload = sha256(content).digest()+content
            current = _sha(_read(self._file)) if os.path.lexists(self._file) else None
            _check(current == self._token, 'checkpoint generation changed')
            if self._library:
                self._library.save(payload, phase)
                self._bind_library()
                current = _sha(_read(self._file)) if os.path.lexists(self._file) else None
                _check(current == self._token, 'checkpoint changed during Library write')
            _publish(self._file, payload, replace=prev is not None)
            self._load()
            _check(self._token == _sha(payload), 'checkpoint readback failed')
            if self._library:
                self._library.failed = False
            return self.head
        except OSError as exc:
            raise Hold('checkpoint persistence failed') from exc

    def _reserve(self, head):
        """Retain the settled files. Only this lease may see the pending head."""
        lib = self._library
        _check(_sha(_read(self._file)) == self._token, 'changed checkpoint before ticket')
        intent = dict(schema='DIVISION_INTENT_1', slot=self.slot, phase='PENDING',
                      event_sha256=_sha(_pack(head['event'])),
                      request_sha256=_sha(_pack(head['request'])),
                      meta_sha256=_sha(_pack(head['meta'])), generation=head['generation'],
                      checkpoint_id=lib.file_id, checkpoint_version=lib.version,
                      checkpoint_sha256=self._token)
        lib.reserve(_pack(intent))
        self._bind_library()
        _check(_sha(_read(self._file)) == self._token, 'changed checkpoint during ticket')
        self._head = deepcopy(dict(head, ticket=lib.ticket))
        lib.failed = False

    def restore(self, base_dir):
        self.require_idle()
        paths = self._paths(base_dir, self._bytes)
        try:
            present = {k for k,p in paths.items() if os.path.lexists(p)}
            _check(not present or len(present)==len(paths), 'partial runtime state')
            for k,p in paths.items():
                _sqlite(p, self._bytes[k])
                if present:
                    _check(_read(p)==self._bytes[k], 'local checkpoint conflict')
            if not present:
                for k,p in paths.items():
                    _publish(p, self._bytes[k], replace=False)
                _check(all(_read(p)==self._bytes[k] for k,p in paths.items()), 'restore verification failed')
            return not present
        except OSError as exc:
            raise Hold('cannot restore checkpoint') from exc
