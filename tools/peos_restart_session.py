"""Restart boundary for a host-managed FULL division conversation.

Enroll a private, booted session once. The host must use the same authenticated
identity, stable DB basename, private durable directory and ledger binding on
each new Session. Only dispatch and confirm mutate an enrolled DB. Writers
outside this lease or changes to a pinned ledger require separate reconciliation.
"""
from copy import deepcopy
from dataclasses import asdict
import sqlite3

from peos_generation import review_confirmed
from peos_voice_resume import verify_advance, voice_ids
from peos_restart import Hold, Vault
from peos_reply_evidence import checked_target
from peos_scoped_ledger import Ack, Snapshot, digest, encode, latest, stamp, valid_version


def check(condition, reason):
    if not condition:
        raise Hold(reason)


def _archive(rows, proof):
    """Read-only imported context. Never synthesize a sent entry, receipt or time."""
    prior, answers, view, gaps = {}, {}, [], []
    cid = proof['cid']
    for row in rows:
        if row['conversation_id'] != cid:
            continue
        number, tid = row['ledger_seq'], row['turn_id']
        check(type(row.get('user_verbatim')) is str and row['user_verbatim'].strip(),
              'no historical source text')
        prev = row.get('previous_assistant_final')
        if prev is not None:
            key, issue = checked_target(prev, prior, cid)
            receipt = row.get('previous_preprocessing_receipt')
            check(not issue and prev['status'] == 'FULL' and key not in answers
                  and type(receipt) is dict and receipt.get('destination') == proof['binding']
                  and (receipt['conversation_id'], receipt['ledger_seq'], receipt['turn_id']) == key,
                  'unbound historical final')
            answers[key] = prev['assistant_verbatim']
        key = (cid, number, tid)
        prior[key] = row['user_verbatim']
        reply = row.get('recovered_assistant_final')
        if reply is not None:
            check(checked_target(reply, {key}, cid) == (key, None) and reply['status'] == 'FULL',
                  'unbound recovered final')
            answers[key] = reply['assistant_verbatim']
    for key, user in prior.items():
        source = 'archive:' + str(key[1])
        view.append(dict(source=source, role=proof['role'], kind='REQUEST', text=user))
        if key in answers:
            view.append(dict(source=source+':reply', role=proof['role'], kind='ASSISTANT',
                             text=answers[key]))
        else:
            gaps.append(source)
    return dict(proof=proof, reserved=[key[2] for key in prior], view=view, missing_finals=gaps)


class _PinnedAdapter:
    """Check the exact snapshot used by commit, even after a successful preflight."""
    def __init__(self, restart, event, checkpoint):
        self.restart = restart
        self.session = restart.session
        self.binding = self.session.binding
        self.adapter = self.session.adapter
        self.zero_based_versions = getattr(self.adapter, 'zero_based_versions', False)
        self.remote = checkpoint['remote']
        self.event = event

    def read(self, **kwargs):
        self.restart.authorized()
        snap = self.adapter.read(**kwargs)
        if not kwargs:
            check(stamp(snap) == self.remote, 'ledger changed before reservation')
        return snap

    def replace(self, version, data):
        self.restart.authorized()
        check(version == self.remote['version'] and
              digest(data[:self.remote['size']]) == self.remote['digest'],
              'different ledger prefix')
        # Only the single row reserved by this dispatch may follow the prefix.
        with self.session.transaction(readonly=True) as db:
            row = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',
                             (self.session.cid, self.event)).fetchone()
            check(row and data[self.remote['size']:] == (row[0]+'\n').encode(),
                  'unexpected append')
        return self.adapter.replace(version, data)


class Restart:
    def __init__(self, session, directory, identity):
        check(type(identity) is dict and identity and all(
            type(k) is str and k.strip() and type(v) is str and v.strip()
            for k, v in identity.items()), 'authenticated restart identity required')
        self.session = session
        self.binding = session.binding
        self.conversation = session.cid
        self.path = session.path
        self.vault = Vault(directory, dict(scope='FULL_DIVISION', host=identity,
                                          binding=asdict(self.binding), cid=self.conversation,
                                          database=self.path.name))
        self._library_pin = None

    def pin_library(self, *, mode, checkpoint, directory_id, file_id, minimum_version):
        """Trusted host binding for a disposable workdir. Never enroll from this path."""
        check(self._library_pin is None and mode in ('GENERAL', 'MOTHER')
              and checkpoint == self.vault.slot+'.checkpoint'
              and all(type(x) is str and x and x.strip() == x for x in (directory_id, file_id))
              and type(minimum_version) is int and minimum_version >= 0,
              'invalid FULL checkpoint binding')
        self._library_pin = mode, directory_id, file_id, minimum_version

    def authorized(self):
        s = self.session
        check(s.binding == self.binding and s.cid == self.conversation and s.path == self.path
              and s.key == digest([asdict(self.binding), self.conversation]),
              'changed conversation binding')
        access = {'read', 'readback', 'update'}
        check(access | {'session', 'history', 'processor', 'local'} <= s.grants()
              and s.adapter is not None and s.adapter.binding == self.binding
              and access <= set(s.adapter.capabilities), 'restart access unavailable')

    def verify_registration(self, db, *, readonly):
        slot = db.execute('SELECT slot FROM full_restart').fetchall()
        check(slot == [(self.vault.slot,)], 'different restart owner')
        if not readonly:
            self.vault._held()

    def guarded_adapter(self, tid):
        head = self.vault.head
        check(head and head['phase'] == 'PENDING' and head['event'] == tid,
              'missing dispatch intent')
        return _PinnedAdapter(self, tid, head['meta'])

    def verify_receipt(self, receipt):
        meta = self.vault.head['meta']
        check(receipt['sync'] == 'VERIFIED' and receipt['ack'] is True
              and receipt['readback'] == 'MATCH' and receipt['local'] is True
              and receipt['verified']['version'] == meta['remote']['version']+1
              and receipt['ledger_seq'] == meta['count']+1, 'unresolved ledger write')

    def _inspect(self, released=None, *, incoming=None):
        """Verify the local history, receipt links and exact remote rows as one unit."""
        try:
            return self._verified_state(released, incoming)
        except Hold:
            raise
        except (OSError, KeyError, ValueError, TypeError, AttributeError, sqlite3.Error) as exc:
            raise Hold('cannot verify FULL checkpoint') from exc

    def _verified_state(self, released, incoming):
        s = self.session
        self.authorized()
        with s.transaction(readonly=True) as db:
            check(db.execute('SELECT cid FROM session').fetchall() == [(s.cid,)],
                  'dedicated conversation database required')
            if self.vault.head is not None:
                self.verify_registration(db, readonly=True)
            state = s.load(db)
            s.runtime(state)
            check(state['mode'] == 'FULL' and state['role'] in ('GENERAL','MOTHER')
                  and state['boot']['booted'] and not state['boot']['pending']
                  and not state['paused'] and state['exempt'] is None
                  and not state['active'] and s.valid_history(state),
                  'not a settled FULL conversation')
            floor = s.floor(db)
            snap, rows = latest(s.adapter, s.binding, floor)
            remote = stamp(snap)
            head = self.vault.head
            prior = head['meta'] if head else {}
            ranges = prior.get('voice', [])
            advance = incoming is not None and head['phase'] in ('READY', 'COMMITTED') and remote != prior['remote']
            if advance:
                ranges = verify_advance(s.adapter, s.cid, prior, snap, rows)
            else:
                check(floor is None or remote == floor, 'unrecognized ledger advance')
            # Only post-cutover rows can have local FULL dispatch receipts. The
            # original bytes and reserved IDs remain pinned on every restore.
            count = len(rows)
            cut = 0
            if 'migration' in state:
                self.verify_registration(db, readonly=True)
                archive = state['migration']
                proof = archive['proof']
                cut, target = proof['count'], proof['target']
                check(floor and proof['slot'] == self.vault.slot and proof['cid'] == s.cid
                      and proof['binding'] == asdict(self.binding) and proof['role'] == state['role']
                      and 0 < cut <= count and target['version'] + count-cut
                      - sum(last-first for first, last in ranges) == snap.version
                      and digest(snap.data[:target['size']]) == target['digest']
                      and len(snap.data[:target['size']].splitlines()) == cut
                      and archive == _archive(rows[:cut], proof), 'different imported history')
            voices = voice_ids(rows, s.cid, ranges, cut)
            check(incoming not in voices and not voices.intersection(state['sent']),
                  'voice event cannot be reused as text')
            rows = [r for r in rows[cut:] if r['conversation_id'] != s.cid or r['turn_id'] not in voices]
            local = {tid: row for cid, tid, row in db.execute('SELECT cid,tid,row FROM journal')
                     if cid == s.cid}
            sent = {tid: record for tid, record in state['sent'].items() if type(record) is dict}
            check(len(local) == db.execute('SELECT count(*) FROM journal').fetchone()[0]
                  and set(local) == set(sent)
                  and local == {r['turn_id']: encode(r) for r in rows if r['conversation_id'] == s.cid},
                  'journal, conversation and ledger disagree')
            check({tid for tid, entry in sent.items() if entry['observed'] is None}
                  == ({released} if released else set()), 'outstanding final observation')
            for row in rows:
                if row['conversation_id'] != s.cid:
                    continue
                tid = row['turn_id']
                report = sent[tid]['report']
                receipt = report['receipt']
                check(review_confirmed('FULL', report)
                      and report['turn_token'] == digest([s.key, tid])
                      and receipt['sync'] == 'VERIFIED' and receipt['ack'] is True
                      and receipt['readback'] == 'MATCH'
                      and receipt['conversation_id'] == s.cid and receipt['turn_id'] == tid
                      and receipt['ledger_seq'] == row['ledger_seq']
                      and receipt['destination'] == asdict(s.binding),
                      'unverified turn or receipt')
            check(len(state['pending']) <= 1 and (not sent or floor is not None),
                  'unresolved local history')
            self.authorized()
            meta = dict(remote=remote, floor=floor, count=count, cid=s.cid, role=state['role'],
                        version=state['version'], state=digest(state))
            if ranges:
                meta['voice'] = ranges
            if incoming is not None:
                # Compare every other field to the untouched checkpoint. Only
                # the upcoming PENDING intent may adopt the verified new pin.
                expected = dict(prior, remote=remote, count=count, voice=ranges) if advance else prior
                check(meta == expected, 'different restart state or ledger')
            return state, meta

    def _save(self, phase, event, request, meta):
        self.authorized()
        self.vault.save(self.path.parent, [self.path.name], phase=phase, event=event,
                        request=request, meta=meta)

    def enroll(self):
        with self.vault.locked() as v:
            check(v.head is None, 'already enrolled')
            _, meta = self._inspect()
            with self.session.transaction() as db:
                check(meta['state'] == digest(self.session.load(db)), 'state changed during enrollment')
                db.execute('CREATE TABLE IF NOT EXISTS full_restart(slot TEXT PRIMARY KEY)')
                check(not db.execute('SELECT 1 FROM full_restart').fetchone(),
                      'never enroll an existing checkpoint as a new session')
                db.execute('INSERT INTO full_restart VALUES(?)', (v.slot,))
            self._save('READY', None, None, meta)
            return meta['version']

    def migrate(self, base, ack, events, role, topic, approve):
        """Host only. Verify an already acknowledged transcript CAS before registration."""
        from peos_migration import verify_tail
        s = self.session
        with self.vault.locked() as v:
            self.authorized()
            check(v.head is None and callable(approve) and role in ('GENERAL', 'MOTHER')
                  and type(topic) is str and topic.strip() and type(events) is list and events,
                  'explicit one-time FULL recovery required')
            events = deepcopy(events)
            check(type(base) is Snapshot and base.binding == self.binding
                  and valid_version(s.adapter, base.version) and type(base.data) is bytes and base.data
                  and type(base.file_id) is str and base.file_id.strip()
                  and type(ack) is Ack and ack.success is True and ack.binding == self.binding
                  and type(ack.version) is int and ack.version == base.version+1
                  and type(ack.file_id) is str and ack.file_id.strip() and ack.file_id != base.file_id,
                  'unbound migration acknowledgement')
            try:
                with s.transaction() as db:
                    state = s.load(db)
                    s.runtime(state)
                    check(db.execute('SELECT cid FROM session').fetchall() == [(s.cid,)]
                          and not db.execute('SELECT 1 FROM journal').fetchone()
                          and not db.execute("SELECT 1 FROM sqlite_master WHERE name='full_restart'").fetchone()
                          and s.floor(db) is None and state['mode'] == 'FULL' and state['role'] == role
                          and state['boot']['booted'] and not state['boot']['pending']
                          and state['exempt'] is None and not state['paused'] and not state['active']
                          and not state['pending'] and not state['history'] and 'migration' not in state
                          and all(type(t) is str for t in state['sent'].values())
                          and state['version'] == len(state['sent'])+len(state['changes'])
                          and s.valid_history(state), 'fresh dedicated booted FULL session required')
                    snap, rows = latest(s.adapter, self.binding, stamp(base))
                    n = len(rows)-len(events)
                    check((snap.version, snap.file_id) == (ack.version, ack.file_id)
                          and n > 0 and rows[n-1]['conversation_id'] == s.cid
                          and verify_tail(snap.data, base.version, s.cid, events) == base.data,
                          'unbound transcript or prior conversation')
                    proof = dict(slot=v.slot, binding=asdict(self.binding), cid=s.cid, role=role,
                                 topic=topic, base=stamp(base), target=stamp(snap), count=len(rows),
                                 transcript=digest(events), boot=digest(state), mode='FULL')
                    archive = _archive(rows, proof)
                    check(not set(archive['reserved']).intersection(state['sent'])
                          and approve(self.binding, deepcopy(proof)) is True,
                          'missing authenticated recovery approval')
                    self.authorized()
                    again = s.adapter.read(version=ack.version, file_id=ack.file_id)
                    check(type(again) is Snapshot and type(again.data) is bytes
                          and type(again.version) is int and again == snap
                          and latest(s.adapter, self.binding, stamp(snap))[0] == snap,
                          'different migration readback')
                    self.authorized()
                    state.update(migration=archive, version=state['version']+1)
                    db.execute('UPDATE scope SET floor=? WHERE id=1', (encode(stamp(snap)),))
                    db.execute('CREATE TABLE full_restart(slot TEXT PRIMARY KEY)')
                    db.execute('INSERT INTO full_restart VALUES(?)', (v.slot,))
                    s.save(db, state)
                _, meta = self._inspect()
                check(meta['state'] == digest(state), 'migration changed before enrollment')
                self._save('READY', None, None, meta)
                return meta['version']
            except Hold:
                raise
            except (OSError, KeyError, ValueError, TypeError, AttributeError, sqlite3.Error) as exc:
                raise Hold('cannot verify FULL migration') from exc

    def _restore(self, incoming=None):
        self.authorized()
        head = self.vault.require_idle()
        if self._library_pin is not None:
            mode, directory, file_id, floor = self._library_pin
            provider = self.vault._library
            check(provider is not None and provider.directory == directory
                  and provider.file_id == file_id and provider.version >= floor
                  and head['meta'].get('role') == mode
                  and head['meta'].get('cid') == self.conversation
                  and set(head['files']) == {self.path.name},
                  'changed FULL checkpoint, role or host')
        self.vault.restore(self.path.parent)
        state, meta = self._inspect(head['event'] if head['phase']=='RELEASED' else None,
                                    incoming=incoming)
        if incoming is None:
            check(meta == head['meta'], 'different restart state or ledger')
        else:
            head['meta'] = meta  # private copy, never mutate the saved checkpoint
        for event, request in head['seen'].items():
            check(state['sent'][event]['fingerprint'] == request, 'different saved request')
        return head, state

    def dispatch(self, tid, question, *, expected, **options):
        request = digest([tid, question, options['topic'], options['kind'], options['task']])
        with self.vault.locked() as v:
            head, state = self._restore(tid)
            check(tid not in state.get('migration', {}).get('reserved', ()), 'historical turn ID')
            if v.seen(tid, request) or tid in state['sent']:
                sent = state['sent'][tid]
                check(type(sent) is dict and sent.get('fingerprint') == request,
                      'different or unverified earlier request')
                return None
            check(head['phase'] != 'RELEASED', 'awaiting host confirmation')
            version = state['version']
            check(expected is None or (type(expected) is int and expected == version),
                  'stale expected version')
            check(type(question) is str and question.strip() and type(options['topic']) is str
                  and options['kind'] in ('REQUEST','CORRECTION','AGREED','UNDECIDED','HOLD','OLD_PROPOSAL')
                  and (options['task'] is None or type(options['task']) is str)
                  and options['_resume_pin'] is None and options['review_enabled']
                  and all(callable(options[k]) for k in ('generator','inspect','reviewer')),
                  'invalid FULL dispatch')
            # The durable intent survives an interrupted append, failed generation,
            # unknown release or loss of the entire ephemeral working directory.
            self._save('PENDING', tid, request, head['meta'])
            result = self.session._dispatch(tid, question, expected=version, **options)
            check(result and result.get('pre_send_checked') is True, 'unresolved release')
            state, meta = self._inspect(tid)
            check(meta['version'] == version+1 and state['sent'][tid]['fingerprint'] == request
                  and meta['remote'] == result['receipt']['verified'], 'unexpected release')
            self._save('RELEASED', tid, request, meta)
            return result

    def confirm(self, tid, final, *, displayed):
        with self.vault.locked():
            head, state = self._restore()
            sent = state['sent'].get(tid)
            check(type(sent) is dict, 'unknown final')
            if sent['observed'] is not None:
                check(sent['observed'] == final, 'conflicting final')
                return False
            check(head['phase']=='RELEASED' and head['event']==tid
                  and head['request']==sent['fingerprint']
                  and sent['report']['prepared_response'] == final, 'unbound final')
            report = self.session._confirm(tid, final, displayed=displayed)
            _, meta = self._inspect()
            check(report and meta['version'] == state['version']+1
                  and meta['remote'] == head['meta']['remote'], 'unexpected confirmation')
            self._save('COMMITTED', tid, head['request'], meta)
            return report
