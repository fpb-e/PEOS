"""Authenticated recovery of an existing FULL CID with a disposable working DB.

No account calls. Both modes use the production Session and Vault and synthetic
host authentication, storage, independent review workers and receiving callback.
"""
from dataclasses import asdict, replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scoped_session as fx
import test_restart_process as cold
from peos_migration import build_batch
from peos_restart import Hold
from peos_scoped_ledger import Ack, Conflict, digest, encode, lines, stamp
from peos_scoped_session import Notice, Session


EVENTS = [dict(user='途中の発言', assistant=None),
          dict(user='続きです。', assistant='記録の続きです。')]


class BatchStore(fx.Storage):
    """One CAS for the batch. Later workers read the identical immutable version."""
    def __init__(self, ledger):
        super().__init__(ledger.binding)
        self.ledger = ledger

    def replace(self, version, data):
        if version != self.saved.version or self.ledger.read() != self.saved:
            raise Conflict
        if not data.startswith(self.saved.data):
            raise ValueError('prefix changed')
        with (self.ledger.root/str(version+1)).open('xb') as target:
            target.write(data)
        self.writes += 1
        self.saved = self.ledger.read()
        return Ack(self.binding, self.saved.version, self.saved.file_id, True)


def boot(session, role, mode='FULL'):
    session.install(mode=mode)
    if role == 'MOTHER':
        session.transition(Notice('tenant', session.cid, 0, 'GENERAL', role, 'confirmed',
                                  'switch', 1, int(time.time())+3600))
        session.boot('boot', expected=1)
    else:
        session.boot('boot', expected=0)
        session.boot('name', event='NAME', name='青', expected=1)


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root/'session.db'
        self.ledger = cold.Ledger(self.root/'ledger')
        self.ledger.root.mkdir()
        self.store = BatchStore(self.ledger)
        self.rights = set(cold.RIGHTS)
        self.role = 'GENERAL'

    def open(self, *, role=None, account='demo', conversation=None):
        role = role or self.role
        cid = conversation or 'chat-'+role
        return Session(cold.ROOT, self.db, self.store.binding, cid,
                       access=lambda b,c: set(self.rights), authorize=lambda b,n: n.evidence=='confirmed',
                       adapter=self.store, restart_dir=self.root/'checkpoint',
                       restart_identity=dict(host_account=account, conversation=cid))

    def prepare(self, mode='FULL'):
        s = self.open()
        boot(s, self.role, mode)
        # An independent CID may share the remote file, never the working DB or context.
        rows = [dict(conversation_id='other', turn_id='alien', ledger_seq=1, user_verbatim='別の会話'),
                dict(conversation_id=s.cid, turn_id='first', ledger_seq=2, user_verbatim='先ほどの発言')]
        raw = b''.join((encode(x)+'\n').encode() for x in rows)
        (self.ledger.root/'8').write_bytes(raw)
        base = self.store.saved = self.ledger.read()
        data = build_batch(raw, base.version, s.cid, EVENTS, authorize=True)
        ack = self.store.replace(base.version, data)
        with s.transaction(readonly=True) as db:
            initial = digest(s.load(db))
        proof = dict(slot=s._restart.vault.slot, binding=asdict(s.binding), cid=s.cid, role=self.role,
                     topic='chat', base=stamp(base), target=stamp(self.store.saved), count=4,
                     transcript=digest(EVENTS), boot=initial, mode='FULL')
        self.params = dict(base=base, ack=ack, events=EVENTS, role=self.role, topic='chat',
                           approve=lambda b,p: b==s.binding and p==proof)
        return s

    def exercise(self, role):
        self.role = role
        s = self.prepare()
        snap = self.store.saved
        rows = lines(snap.data)
        self.assertTrue(all(row['user_turn_observed_at_jst'] is None for row in rows[-2:]))
        self.assertEqual(s.migrate_restart(**self.params), 3)
        self.assertEqual(self.store.writes, 1)
        with s.transaction(readonly=True) as db:
            state = s.load(db)
            self.assertEqual(state['migration']['missing_finals'], ['archive:2','archive:3'])
            self.assertEqual(state['pending'], [])
            self.assertFalse([x for x in state['sent'].values() if type(x) is dict])
            self.assertFalse(s.snapshot(state, self.rights, 'other', role, db=db)['history'])
        self.db.unlink()
        with self.assertRaises(Hold):
            self.open().migrate_restart(**self.params)
        for tid in ('first', rows[-1]['turn_id']):
            with self.assertRaisesRegex(Hold, 'historical turn ID'):
                self.open().dispatch(tid, '続きです。', topic='chat',
                                     generator=lambda c,e: fx.received(c, 'はい。'),
                                     inspect=fx.accepted, reviewer=fx.evaluate)
        self.assertEqual(self.store.saved, snap)
        self.db.unlink()
        history = ['先ほどの発言', EVENTS[0]['user'], EVENTS[1]['user'], EVENTS[1]['assistant']]
        for tid, replay in [('a',False), ('a',True), ('b',False), ('a',True)]:
            old = self.ledger.read()
            with TemporaryDirectory() as work:
                event = cold.child('host', str(self.root), role, tid, cwd=work)
            self.assertFalse(Path(work).exists())
            current = self.ledger.read()
            self.assertEqual(event['replay'], replay)
            if replay:
                self.assertEqual(old, current)
                self.assertEqual(event['writes'], 0)
                continue
            self.assertEqual(event['receiver']['history_sha256'], digest(history))
            self.assertTrue(current.data.startswith(old.data))
            self.assertEqual(current.version, old.version+1)
            self.assertEqual(event['full_readback'], stamp(current))
            row = lines(current.data)[-1]
            self.assertEqual((row['conversation_id'], row['turn_id']), (s.cid, tid))
            if tid == 'a':
                self.assertNotIn('previous_assistant_final', row)
                self.assertNotIn('previous_preprocessing_receipt', row)
            else:
                self.assertEqual(row['previous_assistant_final']['assistant_verbatim'], history[-1])
                self.assertEqual(row['previous_preprocessing_receipt']['turn_id'], 'a')
            history.extend([cold.EVENTS[tid], event['final']])

    def test_general_cold_process(self):
        self.exercise('GENERAL')

    def test_mother_cold_process(self):
        self.exercise('MOTHER')

    def test_previous_confirmed_pair_kept_and_last_ledger_reply_unknown(self):
        # Old local state is genuinely discarded. Only the first final reached
        # the ledger, carried by the second turn. Its successor remains unknown.
        s = self.open()
        (self.ledger.root/'1').write_bytes(b'')
        self.store.saved = self.ledger.read()
        old = Session(cold.ROOT, self.db, s.binding, s.cid, access=s.access,
                      authorize=s.authorize, adapter=self.store)
        boot(old, self.role)
        replies = []
        for tid, question in (('old1','案を見て'), ('old2','もう一度')):
            result = old.dispatch(tid, question, expected=old.resume()['version'], topic='chat',
                                  generator=lambda c,e: fx.received(c, '今の条件では延期がいい。'),
                                  reviewer=fx.evaluate, inspect=fx.accepted)
            replies.append(result['prepared_response'])
            old.confirm(tid, replies[-1])
        base = self.store.saved
        self.db.unlink()
        boot(s, self.role)
        target = build_batch(base.data, base.version, s.cid, EVENTS, authorize=True)
        ack = self.store.replace(base.version, target)
        s.migrate_restart(base=base, ack=ack, events=EVENTS, topic='chat', role=self.role,
                          approve=lambda b,p: b==s.binding and p['base']==stamp(base) and
                          p['target']==stamp(self.store.saved) and p['cid']==s.cid and
                          p['transcript']==digest(EVENTS))
        with s.transaction(readonly=True) as db:
            view = s.snapshot(s.load(db), self.rights, 'chat', self.role, db=db)
        self.assertEqual([item['text'] for item in view['history']][:4],
                         ['案を見て', replies[0], 'もう一度', EVENTS[0]['user']])
        self.assertEqual(view['continuity']['missing_finals'], ['archive:2','archive:3'])

    def test_refuse_changed_bindings_and_readback(self):
        s = self.prepare()
        p = self.params
        for changes in (dict(approve=lambda b,p: 1), dict(approve=None),
                        dict(base=replace(p['base'], data=b'wrong\n')),
                        dict(base=replace(p['base'], file_id='different')),
                        dict(ack=replace(p['ack'], success=False)),
                        dict(ack=replace(p['ack'], version=11)),
                        dict(ack=replace(p['ack'], file_id='different')),
                        dict(events=EVENTS[::-1]), dict(events=EVENTS[1:]),
                        dict(topic='foreign'), dict(role='MOTHER')):
            with self.subTest(changes=changes.keys()), self.assertRaises(Hold):
                s.migrate_restart(**dict(p, **changes))
        for wrong in (self.open(account='foreign'), self.open(conversation='other')):
            with self.assertRaises(Hold):
                wrong.migrate_restart(**p)
        for fault in ('missing','wrong_snapshot','readback','wrong_version_id','readback_error'):
            self.store.fault = fault
            with self.subTest(fault=fault), self.assertRaises(Hold):
                s.migrate_restart(**p)
            self.assertFalse(list((self.root/'checkpoint').glob('*.checkpoint')))
        self.store.fault = ''
        self.assertEqual(s.migrate_restart(**p), 3)
        self.assertEqual(self.store.writes, 1)

    def test_no_implicit_or_live_migration(self):
        s = self.prepare()
        with self.assertRaises(Hold):
            s.enroll_restart()
        s.correct(2, 'chat', '既にライブの履歴あり')
        with self.assertRaises(Hold):
            s.migrate_restart(**self.params)
        self.assertEqual(self.store.writes, 1)

    def test_core_denied(self):
        s = self.prepare('CORE')
        with self.assertRaises(Hold):
            s.migrate_restart(**self.params)

    def test_revocation_and_concurrent_advance(self):
        s = self.prepare()
        def revoke(binding, proof):
            self.rights.discard('history')
            return True
        with self.assertRaises(Hold):
            s.migrate_restart(**dict(self.params, approve=revoke))
        self.rights.add('history')
        def race(binding, proof):
            self.store.saved = replace(self.store.saved, data=self.store.saved.data+b' ')
            return True
        with self.assertRaises(Hold):
            s.migrate_restart(**dict(self.params, approve=race))
        self.assertFalse(list((self.root/'checkpoint').glob('*.checkpoint')))


if __name__ == '__main__':
    unittest.main()
