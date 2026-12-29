"""python3 -IB tests/test_division_move.py /fresh/evidence-dir

Exercise FULL division with no external account or model. Dispose of the whole
process, checkout, database, cache and mailbox between groups. Only the synthetic
host's ledger, checkpoint and authenticated metadata survive. Test observations
are written outside the work tree and are never used to restore the session.
"""
from dataclasses import asdict
import json
import os
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile, ZIP_DEFLATED
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
sys.path[:0] = [str(ROOT/'tools'), str(SCRIPT.parent)]
import test_library_checkpoint as mailbox
import test_restart_process as fx
from peos_portable import deploy, division
from peos_persistent_ledger import PersistentLedger
from peos_scoped_ledger import Binding
from peos_receive_audit import append as audit_append
from peos_scoped_ledger import digest, encode, lines, stamp
from peos_scoped_session import Notice, Session


GROUPS = (('seed', 'a'), ('b', 'c'), ('d', 'e'), ('f',), ('g',))
EVENTS = dict(fx.EVENTS, d='うん', e='おはよう', f='うん', g='うん')
IDENTITY = {'host_account': 'demo'}


class MeasuredLedger(PersistentLedger):
    def __init__(self, root, create=False):
        self.writes, self.pins = 0, []
        super().__init__(root, Binding('demo','tenant','fixture','durable-ledger'), create=create)

    def read(self, version=None, file_id=None):
        snap = super().read(version,file_id)
        if version is not None:
            self.pins.append(stamp(snap))
        return snap

    def replace(self, version, data):
        self.writes += 1
        return super().replace(version,data)


def planned():
    for mode in fx.ADDRESS:
        for index, group in enumerate(GROUPS):
            for event in group:
                yield dict(mode=mode, cid='chat-'+mode, event=event,
                           after_restart=index > 0 and event == group[0])


def append(path, value):
    with path.open('a') as stream:
        stream.write(encode(value)+'\n')
        stream.flush()
        os.fsync(stream.fileno())


def fixture_mailbox(base, io, first):
    """The service, not the host process, retains checkpoint versions."""
    case = mailbox.LibraryCheckpointTests()
    versions = base/'versions'
    case.io, case.log, case.fault, case.enroll = io, [], '', first
    case.version = case.data = None
    if not first:
        case.version = max(int(p.name) for p in versions.iterdir())
        case.data = (versions/str(case.version)).read_bytes()

    def respond(delay):
        req, = io.glob('*.req')
        assert json.loads(req.read_bytes())['name'] == case.name
        prev = case.version
        case.host(delay)
        if case.version != prev:
            with (versions/str(case.version)).open('xb') as stream:
                stream.write(case.data)

    case.respond = respond
    return case


def enroll(work, mode, store, service, auth):
    (work/'runtime').mkdir(mode=0o700)
    session = Session(ROOT, work/'runtime'/'session.db', store.binding, 'chat-'+mode,
                      restart_dir=work/'cache', restart_identity=IDENTITY, adapter=store, **auth)
    session.install(mode='FULL', delivery='ZIP' if mode == 'MOTHER' else 'FIVE_FILES')
    if mode == 'MOTHER':
        session.transition(Notice('tenant', session.cid, 0, 'GENERAL', mode, 'confirmed',
                                  'switch', 1, int(time.time())+3600))
        session.boot('boot', expected=1)
    else:
        session.boot('boot', expected=0)
        session.boot('name', event='NAME', name=fx.ADDRESS[mode], expected=1)
    service.name = session._restart.vault.slot+'.checkpoint'
    session.enroll_restart()
    service.enroll = False
    assert service.version == 0
    return dict(mode=mode, cid=session.cid, identity=IDENTITY, binding=asdict(store.binding),
                database=session.path.name, checkpoint=service.name,
                directory_id='folder', file_id='stable', minimum_version=service.version)


def drive(work, service, store, auth, config, event, trace, replay, program):
    mode = config['mode']
    calls, reviewed, delivered = [], [], []
    before, writes, version = store.read(), store.writes, service.version

    def reviewer(ctx, token):
        try:
            return findings(ctx, token)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    def findings(ctx, token):
        assert not replay and ctx['after'] == mode and ctx['question'] == EVENTS[event]
        if before.data:
            assert ctx['history_status'] == 'VERIFIED'
            assert ctx['continuity']['same_conversation'] and ctx['continuity']['same_user']
        for role in fx.ROLES:
            note = fx.child(role, payload=encode(ctx).encode())
            assert note['finding']['role'] == role and note['finding']['request'] == token
            reviewed.append(note)
        return [n['finding'] for n in reviewed]

    def generator(ctx, errors):
        assert not replay and not errors
        packet = fx.child('receive', payload=encode(ctx).encode())
        delivered.append(packet)
        return packet['reply']

    def inspect(ctx, body):
        assert digest(ctx) == delivered[0]['input_sha256'] and body == delivered[0]['reply']['body']
        return dict.fromkeys(fx.CHECKS, True)

    def emit(record):
        calls.append(record)
        audit_append(trace, dict(record, replay=replay, pid=os.getpid(), work_sha256=digest(str(work))))

    session, report = division(*program, config, event, EVENTS[event], identity=IDENTITY,
                              adapter=store, reviewer=reviewer, generator=generator,
                              inspect=inspect, emit=emit, **auth)
    assert session.cid == config['cid'] and calls[0]['stage'] == 'receive' and len(calls) == 2
    after = store.read()
    if replay:
        assert calls[1]['stage'] == 'duplicate' and calls[1]['writes'] == 0
        assert lines(after.data)[calls[1]['seq']-1]['turn_id'] == event
        assert report is None and not reviewed and not delivered and after == before
        assert store.writes == writes and service.version == version
        return None
    assert calls[1]['stage'] == 'sync' and calls[1]['stored'] == digest(after.data)
    assert after.data.startswith(before.data) and after.version == before.version+1
    assert store.writes == writes+1 and len(reviewed) == 3 and len(delivered) == 1
    packet = delivered[0]
    assert len({os.getpid(), packet['pid'], *(r['pid'] for r in reviewed)}) == 5
    assert all(report['magi'][k] == packet[k] for k in
               ('roles', 'request_sha256', 'review_sha256', 'input_sha256', 'turn'))
    assert report['receipt']['verified'] == stamp(after) and stamp(after) in store.pins
    final = report['prepared_response']
    assert session.confirm(event, final)['matched']
    assert service.version == version+3 and service.log[-4:] == ['PENDING','RELEASED','fetch','COMMITTED']
    config['minimum_version'] = service.version
    return dict(event=event, history=packet['history_sha256'], final=final)


def host(base, trace, mode, index, fingerprint):
    work = Path.cwd()
    assert list(work.iterdir()) == [ROOT] and ROOT == work/'program'
    program = base/'source.zip', work, fingerprint
    io = work.parent/'exchange'
    io.mkdir(mode=0o700)
    os.environ['PEOS_LIBRARY_IO'] = str(io)
    service = fixture_mailbox(base, io, index == 0)
    store = MeasuredLedger(base/'ledger')
    auth = dict(access=lambda b,c: fx.RIGHTS if b == store.binding and c == 'chat-'+mode else set(),
                authorize=lambda b,n: n.evidence == 'confirmed')
    config_path = base/'trusted.json'
    clock = SimpleNamespace(monotonic=time.monotonic, sleep=service.respond)
    with patch.object(mailbox.bridge, 'time', clock):
        if index == 0:
            config = enroll(work, mode, store, service, auth)
        else:
            config = json.loads(config_path.read_bytes())
            service.name = config['checkpoint']
            assert config['minimum_version'] == service.version and list(work.iterdir()) == [ROOT]
        result = []
        for event in GROUPS[index]:
            result.append(drive(work, service, store, auth, config, event, trace, False, program))
            config_path.write_text(encode(config))
        replay = GROUPS[index-1][-1] if index else GROUPS[0][0]
        drive(work, service, store, auth, config, replay, trace, True, program)
        return dict(pid=os.getpid(), work=str(work), events=result, writes=store.writes)


def exercise(evidence):
    evidence = Path(evidence).resolve()
    evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(evidence.iterdir()):
        raise ValueError('fresh evidence directory required')
    for row in planned():
        audit_append(evidence/'plan.jsonl', row)
    trace = evidence/'trace.jsonl'
    for mode in fx.ADDRESS:
        history, ids, processes, paths = [], [], set(), set()
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            archive = base/'source.zip'
            with ZipFile(archive, 'x', ZIP_DEFLATED) as package:
                for name in ('tools', 'prompt', 'runtime', 'bootstrap', 'tests'):
                    for src in sorted((ROOT/name).rglob('*')):
                        if src.is_file() and '__pycache__' not in src.parts:
                            package.write(src, src.relative_to(ROOT))
            fingerprint = digest(archive.read_bytes())
            (base/'versions').mkdir()
            store = MeasuredLedger(base/'ledger',create=True)
            for index, group in enumerate(GROUPS):
                with TemporaryDirectory() as scratch:
                    tree = Path(scratch).resolve()
                    work = tree/'work'
                    work.mkdir(mode=0o700)
                    assert deploy(archive, work/'program', fingerprint, 'division')
                    script = work/'program'/'tests'/SCRIPT.name
                    proc = subprocess.run([sys.executable, '-IB', str(script), 'host', str(base),
                                           str(trace), mode, str(index), fingerprint], cwd=work, check=True,
                                          stdout=subprocess.PIPE, timeout=90)
                    output = json.loads(proc.stdout)
                    assert output['work'] == str(work) and work not in paths
                    assert output['pid'] not in processes and output['writes'] == len(group)
                    paths.add(work)
                    processes.add(output['pid'])
                assert not tree.exists() and all(not p.exists() for p in paths)
                rows = lines(store.read().data)
                assert [x['event'] for x in output['events']] == list(group)
                for item in output['events']:
                    event = item['event']
                    assert item['history'] == digest(history)
                    row = rows[len(ids)]
                    assert row['conversation_id'] == 'chat-'+mode and row['turn_id'] == event
                    assert row['user_verbatim'] == EVENTS[event]
                    if ids:
                        prior = row['previous_assistant_final']
                        assert prior['in_reply_to_turn_id'] == ids[-1]
                        assert prior['assistant_verbatim'] == history[-1]
                    history.extend([EVENTS[event], item['final']])
                    ids.append(event)
                assert len(rows) == len(ids)
                append(evidence/'moves.jsonl', dict(mode=mode, group=index, pid=output['pid'],
                       removed=True, rows=len(rows), work_sha256=digest(str(work)),
                       program_sha256=fingerprint,
                       ledger_sha256=digest(store.read().data)))
            assert ids == list(EVENTS)
    return dict(scope='FULL', fixture='private POSIX ledger with synthetic data, simulated Library and model workers',
                groups_per_mode=len(GROUPS), unique_events=len(list(planned())))


class DivisionMove(unittest.TestCase):
    def test_relocated(self):
        with TemporaryDirectory() as temp:
            exercise(temp)


if __name__ == '__main__':
    if sys.argv[1:2] == ['host']:
        print(encode(host(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5]), sys.argv[6])))
    elif len(sys.argv) == 2:
        print(encode(exercise(sys.argv[1])))
    else:
        unittest.main()
