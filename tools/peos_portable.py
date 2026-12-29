"""Load a pinned FULL code archive into a new, private directory before dispatch.

A trusted host delivers the archive, its independently pinned digest and the
authenticated session binding. No Library identity or path comes from chat text.
"""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tempfile
from zipfile import ZipFile


def _must(ok, reason):
    if not ok:
        raise ValueError(reason)


def _regular(path):
    path = Path(path)
    st = path.lstat()
    _must(path.is_absolute() and path.resolve() == path and stat.S_ISREG(st.st_mode)
          and st.st_nlink == 1 and st.st_size <= 64*1024*1024, 'unsafe program file')
    return path.read_bytes()


def _private(path):
    st = path.lstat()
    _must(path.is_absolute() and path.resolve() == path and stat.S_ISDIR(st.st_mode)
          and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700,
          'private program directory required')


def _program(raw, fingerprint, layout):
    _must(type(raw) is bytes and sha256(raw).hexdigest() == fingerprint,
          'changed FULL package')
    _must(layout in ('owner','division'), 'unknown FULL layout')
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        _must(0 < len(members) < 1400 and sum(m.file_size for m in members) < 64*1024*1024,
              'program size')
        names = set()
        for item in members:
            name = item.filename
            path = PurePosixPath(name)
            _must(name == item.orig_filename == str(path) and path.parts and name not in names
                  and not path.is_absolute() and '..' not in path.parts and chr(92) not in name
                  and not item.is_dir() and not item.flag_bits & 1
                  and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                  and not name.endswith(('.db','.pyc','.checkpoint','.jsonl','.gz'))
                  and not {'runtime_state','ledger','__pycache__'}.intersection(path.parts),
                  'unsafe or stateful archive member')
            names.add(name)
        required = (['library_tab.js','tab.js','active331/turn.py','active331/bridge/owner_restart.py',
                     'public/tools/peos_receive_audit.py'] if layout == 'owner' else
                    ['tools/peos_division_receive.py','tools/peos_receive_audit.py',
                     'tools/peos_restart_session.py'])
        _must(set(required) <= names,'wrong FULL program')
        return {m.filename:archive.read(m) for m in members}


def deploy(archive, workdir, expected_sha256, layout):
    """Create a fresh tree atomically. A warm tree must still match pinned code."""
    work = Path(workdir)
    _private(work.parent)
    _must(work.name not in ('.','..') and work.resolve() == work and work.parent != work,
          'unverified workdir')
    files = _program(_regular(archive), expected_sha256, layout)
    if os.path.lexists(work):
        _private(work)
        for name, data in files.items():
            _must(_regular(work/name) == data,'partial or modified FULL install')
        for path in work.rglob('*'):
            _must(not path.is_symlink(), 'linked program tree')
            if path.is_file() and path.suffix in ('.py','.pyc','.pyo','.so','.js','.pth','.node'):
                _must(path.relative_to(work).as_posix() in files, 'unexpected executable')
        return False
    tmp = Path(tempfile.mkdtemp(dir=work.parent,prefix='.build-'))
    try:
        for name, data in files.items():
            p = tmp/name
            p.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
            with p.open('xb') as f:
                f.write(data)
                os.fchmod(f.fileno(),0o600)
            _must(_regular(p) == data, 'deployment mismatch')
        _must(not os.path.lexists(work), 'concurrent deployment')
        os.rename(tmp,work)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return True


def division(archive, workdir, expected_sha256, config, event, question, **host):
    """Call in a fresh interpreter whose imports are controlled by the host."""
    work = Path(workdir)
    _private(work)
    program = work/'program'
    deploy(archive,program,expected_sha256,'division')
    tools = program/'tools'
    for name, module in tuple(sys.modules.items()):
        if name.startswith('peos_') and name != 'peos_portable' and module is not None:
            _must(Path(getattr(module,'__file__','')).parent == tools,'use fresh interpreter for new FULL path')
    sys.path.insert(0,str(tools))
    from peos_division_receive import receive
    return receive(program,work,config,event,question,**host)


if __name__ == '__main__':
    os.umask(0o077)
    p = json.load(sys.stdin)
    print(json.dumps({'cold':deploy(**p)}))
