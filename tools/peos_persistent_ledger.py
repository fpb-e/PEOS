"""Optional POSIX storage for a FULL division on the host's private durable volume.

The grant-bearing host supplies the location and Binding. Never pass a disposable
runtime directory. A missing ledger is an error except on explicit first setup.
"""
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile

from peos_scoped_ledger import Ack, Binding, Conflict, Snapshot, digest, encode, lines


def require(value):
    if not value:
        raise ValueError('unverified persistent ledger')


def flush(folder):
    fd = os.open(folder, os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class PersistentLedger:
    capabilities = frozenset({'read','readback','update'})

    def __init__(self, directory, binding, *, create=False):
        self.path = Path(directory)
        require(type(binding) is Binding and self.path.is_absolute()
                and self.path.resolve()==self.path and self.path.name not in ('','..'))
        self.binding = binding
        if create is True:
            self.path.mkdir(mode=0o700)
            flush(self.path.parent)
        self._directory()
        self.header = self.path/'binding.json'
        self.file = self.path/'turns.jsonl'
        if create is True:
            self._write(self.file,b'',False)
            self._write(self.header,encode(asdict(binding)).encode(),False)
        self.read()

    def _directory(self):
        st = self.path.lstat()
        require(self.path.resolve()==self.path and stat.S_ISDIR(st.st_mode)
                and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700)

    def _write(self, path, data, replace):
        with tempfile.NamedTemporaryFile(dir=self.path,delete=False) as temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        try:
            if replace:
                os.replace(temp.name,path)
            else:
                os.link(temp.name,path,follow_symlinks=False)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        flush(self.path)

    def _open(self,path):
        self._directory()
        f=os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),'rb')
        try:
            st=os.fstat(f.fileno())
            require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.geteuid()
                    and stat.S_IMODE(st.st_mode)==0o600)
            return f
        except BaseException:
            f.close()
            raise

    def _snapshot(self, header):
        require(os.path.samestat(os.fstat(header.fileno()),self.header.lstat())
                and json.loads(header.read())==asdict(self.binding))
        with self._open(self.file) as f:
            data = f.read()
        return Snapshot(self.binding,len(lines(data))+1,digest(data),data)

    def read(self, version=None, file_id=None):
        with self._open(self.header) as header:
            fcntl.flock(header,fcntl.LOCK_SH)
            snap=self._snapshot(header)
            if version is not None or file_id is not None:
                require((version,file_id)==(snap.version,snap.file_id))
            return snap

    def replace(self, version, data):
        with self._open(self.header) as header:
            fcntl.flock(header,fcntl.LOCK_EX)
            old=self._snapshot(header)
            if type(version) is not int or version!=old.version:
                raise Conflict
            require(type(data) is bytes and data.startswith(old.data)
                    and len(lines(data))==old.version)
            self._write(self.file,data,True)
            return Ack(self.binding,version+1,digest(data),True)
