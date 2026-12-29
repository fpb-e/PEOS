"""Cold FULL dispatch across disposable processes with synthetic durable storage.

Run python3 -IB tests/test_restart_process.py for JSON evidence. The role workers
and the receiving generator are independent deterministic fixture processes.
This exercises the host protocol, not an account, model, or chat client.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
sys.path.insert(0, str(ROOT/'tools'))
from peos_generation import CHECKS, FULL_SCOPE, received, review_confirmed
from peos_response_policy import ROLES
from peos_scoped_ledger import Ack, Binding, Conflict, Snapshot, digest, encode, lines, stamp
from peos_scoped_session import Notice, Session


EVENTS = {'seed': '散歩中に猫を見たよ。', 'a': 'うん', 'b': 'うん', 'c': 'おはよう'}
ADDRESS = {'GENERAL': '青', 'MOTHER': 'お母さん'}
RIGHTS = {'read', 'update', 'readback', 'history', 'local', 'processor', 'session'}


def child(*args, payload=None, cwd=None):
    proc = subprocess.run([sys.executable, '-IB', str(SCRIPT), *args],
                          input=payload, stdout=subprocess.PIPE, cwd=cwd, timeout=30, check=True)
    return json.loads(proc.stdout)


class Ledger:
    """Each acknowledged version is a separate file outside the runtime."""
    capabilities = {'read', 'update', 'readback'}

    def __init__(self, root):
        self.binding = Binding('demo', 'tenant', 'fixture', 'durable-ledger')
        self.root = root
        self.writes = 0
        self.pins = []

    def read(self, version=None, file_id=None):
        path = max(self.root.iterdir(), key=lambda f: int(f.name))
        snap = Snapshot(self.binding, int(path.name), 'obj-'+path.name, path.read_bytes())
        if version is not None:
            assert (version, file_id) == (snap.version, snap.file_id)
            self.pins.append(stamp(snap))
        return snap

    def replace(self, version, data):
        old = self.read()
        if version != old.version:
            raise Conflict
        assert data.startswith(old.data) and len(lines(data)) == len(lines(old.data))+1
        with (self.root/str(version+1)).open('xb') as stream:
            stream.write(data)
        self.writes += 1
        return Ack(self.binding, version+1, 'obj-'+str(version+1), True)


def finding(role, ctx):
    q = ctx['question']
    if role == 'MELCHIOR':
        effect = {'うん': '相づちとして受け取る。', 'おはよう': '朝の挨拶に答える。'}.get(q, '猫の話題に応じる。')
    elif role == 'BALTHASAR':
        effect = '相づちを新しい操作の許可にしない。' if q == 'うん' else '過去の依頼を実行しない。'
    else:
        assert role == 'CASPER'
        effect = ctx['speaker']['address']+'に短く自然に返す。'
    return dict(role=role, basis=['question'], effect=effect, request=digest(ctx))


def worker(name):
    # No receipt, token, expected digest or prior state is passed on the CLI.
    raw = sys.stdin.buffer.read()
    ctx = json.loads(raw)
    assert encode(ctx).encode() == raw
    assert ctx['plan']['magi_scope'] == FULL_SCOPE and ctx['turn']
    assert ctx['speaker']['coordinate'] == ctx['after']
    assert ctx['speaker']['address'] == ADDRESS[ctx['after']]
    assert ctx['preprocessing'] == dict(sync='VERIFIED', local=True, ack=True, readback='MATCH')
    if name in ROLES:
        assert 'review' not in ctx and 'limits' not in ctx
        return dict(pid=os.getpid(), finding=finding(name, ctx))
    assert name == 'receive'
    bare = {k: v for k, v in ctx.items() if k not in ('review', 'limits')}
    notes = ctx['review']['findings']
    assert ctx['review']['state'] == 'REVIEWED' and not ctx['limits']
    assert notes == [finding(role, bare) for role in ROLES]
    assert len({n['effect'] for n in notes}) == 3
    replies = {'うん': 'うん。', 'おはよう': 'おはよう。', EVENTS['seed']: 'どんな猫だった？'}
    return dict(pid=os.getpid(), reply=received(ctx, replies[ctx['question']]),
                bytes=len(raw), input_sha256=digest(raw), request_sha256=digest(bare),
                review_sha256=digest(ctx['review']), roles=[n['role'] for n in notes],
                turn=ctx['turn'], history_sha256=digest([x['text'] for x in ctx['history']]))


def host(durable, mode, tid):
    assert not any(Path.cwd().iterdir())
    store = Ledger(durable/'ledger')
    session = Session(ROOT, Path.cwd()/'session.db', store.binding, 'chat-'+mode,
                      access=lambda b, c: RIGHTS, authorize=lambda b, n: n.evidence == 'confirmed',
                      adapter=store, restart_dir=durable/'checkpoint',
                      restart_identity={'host_account': 'demo', 'conversation': 'chat-'+mode})
    if tid == 'seed':
        session.install(mode='FULL', delivery='ZIP' if mode == 'MOTHER' else 'FIVE_FILES')
        if mode == 'MOTHER':
            session.transition(Notice('tenant', session.cid, session.resume()['version'],
                                      'GENERAL', mode, 'confirmed', 'switch', 1, int(time.time())+3600))
            session.boot('boot', expected=1)
        else:
            session.boot('boot', expected=0)
            session.boot('name', event='NAME', name=ADDRESS[mode], expected=1)
        session.enroll_restart()

    reviews, deliveries = [], []

    def reviewer(ctx, token):
        assert ctx['after'] == mode and ctx['question'] == EVENTS[tid]
        assert ctx['turn'] == digest([session.key, tid])
        if tid != 'seed':
            assert ctx['history_status'] == 'VERIFIED'
            assert ctx['continuity']['same_user'] and ctx['continuity']['same_conversation']
        raw = encode(ctx).encode()
        for role in ROLES:
            item = child(role, payload=raw)
            assert item['finding']['role'] == role and item['finding']['request'] == token
            reviews.append(item)
        return [item['finding'] for item in reviews]

    def generator(ctx, errors):
        assert not errors
        packet = child('receive', payload=encode(ctx).encode())
        deliveries.append(packet)
        return packet['reply']

    def inspect(ctx, body):
        assert body == deliveries[0]['reply']['body'] and digest(ctx) == deliveries[0]['input_sha256']
        return dict.fromkeys(CHECKS, True)

    # No restore, boot, session version lookup, or manual sync on cold start.
    report = session.dispatch(tid, EVENTS[tid], topic='chat', reviewer=reviewer,
                              generator=generator, inspect=inspect)
    event = dict(host_pid=os.getpid(), tid=tid, question=EVENTS[tid], writes=store.writes)
    if report is None:
        assert not reviews and not deliveries and not store.writes
        return dict(event, replay=True)
    assert len(reviews) == 3 and len(deliveries) == store.writes == 1
    packet = deliveries[0]
    assert len({os.getpid(), packet['pid'], *(x['pid'] for x in reviews)}) == 5
    assert review_confirmed('FULL', report)
    proof = report['magi']
    assert all(proof[k] == packet[k] for k in ('roles','request_sha256','review_sha256','input_sha256','turn'))
    assert packet['input_sha256'] == report['received_sha256'] == packet['reply']['received']
    assert report['delivery'] == 'UNCHANGED' and report['pre_send_checked']
    receipt, snap = report['receipt'], store.read()
    assert receipt['sync'] == 'VERIFIED' and receipt['ack'] and receipt['readback'] == 'MATCH'
    assert receipt['verified'] == stamp(snap) and stamp(snap) in store.pins
    assert receipt['readback_sha256'] == digest(snap.data)
    final = report['prepared_response']
    assert session.confirm(tid, final)['matched']
    return dict(event, replay=False, final=final, reviews=reviews, receiver=packet, magi=proof,
                full_readback=stamp(snap), confirmed_sha256=digest(final.encode()))


def exercise(mode):
    history, ids, events = [], [], []
    with TemporaryDirectory() as directory:
        durable = Path(directory).resolve()
        store = Ledger(durable/'ledger')
        store.root.mkdir()
        (store.root/'1').write_bytes(b'')
        for tid in ('seed', 'a', 'a', 'b', 'c', 'a'):
            old = store.read()
            with TemporaryDirectory() as work:
                event = child('host', str(durable), mode, tid, cwd=work)
            assert not Path(work).exists()
            current = store.read()
            assert event['replay'] == (tid in ids)
            if tid in ids:
                assert current == old and event['writes'] == 0
            else:
                assert event['receiver']['history_sha256'] == digest(history)
                assert current.version == old.version+1 and current.data.startswith(old.data)
                assert stamp(current) == event['full_readback']
                rows = lines(current.data)
                assert [r['turn_id'] for r in rows] == ids+[tid]
                assert all(r['conversation_id'] == 'chat-'+mode and
                           r['user_verbatim'] == EVENTS[r['turn_id']] for r in rows)
                if ids:
                    prev = rows[-1]['previous_assistant_final']
                    assert prev['in_reply_to_turn_id'] == ids[-1] and prev['in_reply_to_ledger_seq'] == len(ids)
                    assert prev['assistant_verbatim'] == history[-1]
                    assert prev['sha256_utf8'] == digest(history[-1].encode())
                    prior = rows[-1]['previous_preprocessing_receipt']
                    assert prior['turn_id'] == ids[-1] and prior['verified'] == stamp(old)
                ids.append(tid)
                history.extend([EVENTS[tid], event.pop('final')])
            events.append(dict(event, workdir_removed=True, rows=len(ids)))
        assert ids == list(EVENTS)
        assert len({e['magi']['request_sha256'] for e in events if not e['replay']}) == len(ids)
        return dict(mode=mode, conversation='chat-'+mode, events=events, rows=len(ids))


class RestartProcess(unittest.TestCase):
    def test_cold_dispatch(self):
        for mode in ADDRESS:
            with self.subTest(mode=mode):
                exercise(mode)


if __name__ == '__main__':
    if sys.argv[1:2] == ['host']:
        print(encode(host(Path(sys.argv[2]), *sys.argv[3:])))
    elif sys.argv[1:]:
        print(encode(worker(sys.argv[1])))
    else:
        print(encode(dict(scope='FULL', fixture='synthetic ledger, role workers and generator',
                          runs=[exercise(mode) for mode in ADDRESS])))
