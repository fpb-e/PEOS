"""Host entry point for scoped, persistent conversations.

Use a private database per verified owner/ledger. Only a trusted host supplies
the binding, authorization callbacks, typed events and semantic checks. None
of these operations are exposed to a model or parsed from conversation data.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sqlite3
import time

from peos_affinity_policy import new_state
from peos_clock_receipt import wall
from peos_division_core import DivisionRuntime, load_profile
from peos_ordered_finals import pin, enabled, ORDER
from peos_late_history import projected, ACCESS, CallbackGuard, AccessChanged
from peos_generation import prepare, generate, review_confirmed
from peos_delivery import DeliveryHold, freeze, prepare_send
from peos_reply_evidence import checked_target, visible_reply
from peos_scoped_ledger import commit, diagnose, digest, encode, latest, stamp


@dataclass(frozen=True)
class Notice:
    namespace: str
    conversation: str
    version: int
    before: str
    after: str
    evidence: str
    notification: str
    ordinal: int
    expires: int


def require(ok, message='stale or unauthorized operation'):
    if not ok:
        raise ValueError(message)


def text(value):
    return type(value) is str and bool(value.strip())


class Session:
    def __init__(self, root, database, binding, conversation, *, access, authorize,
                 adapter=None, clock=wall, continuity=None, evidence=None,
                 restart_dir=None, restart_identity=None):
        require(text(conversation))
        self.root, self.path = Path(root), Path(database)
        self.binding, self.cid = binding, conversation
        self.access, self.authorize = access, authorize
        self.adapter, self.clock = adapter, clock
        self.key = digest([asdict(binding), conversation])
        self.continuity, self.evidence = continuity, evidence
        if continuity is not None:
            require(continuity.scope == self.key, 'different continuity owner')
        self._restart = None
        if restart_dir is not None or restart_identity is not None:
            from peos_restart_session import Restart
            self._restart = Restart(self, restart_dir, restart_identity)

    def enroll_restart(self):
        """Host-only, once after binding, boot and role selection, on a private FULL DB."""
        require(self._restart is not None, 'missing restart configuration')
        return self._restart.enroll()

    def migrate_restart(self, *, base, ack, events, role, topic, approve):
        """Enroll after an authorized recovery CAS. The trusted host authenticates
        the exact proof, including the common role/topic of the imported text.
        Never invoke automatically when a checkpoint is missing.
        """
        require(self._restart is not None, 'missing restart configuration')
        return self._restart.migrate(base, ack, events, role, topic, approve)

    def grants(self):
        current = self.access(self.binding, self.cid)
        require('session' in current, 'no permission for the session store')
        return frozenset(current)

    @contextmanager
    def transaction(self, *, create=False, readonly=False):
        self.grants()
        mode = 'rwc' if create else ('ro' if readonly else 'rw')
        db = sqlite3.connect(self.path.resolve().as_uri()+'?mode='+mode,
                             uri=True, isolation_level=None, timeout=5)
        try:
            if not readonly:
                db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
            if create:
                db.execute('CREATE TABLE IF NOT EXISTS scope(id INTEGER PRIMARY KEY, owner TEXT, floor TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS session(cid TEXT PRIMARY KEY, data TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS journal(cid TEXT, tid TEXT, row TEXT, PRIMARY KEY(cid,tid))')
                db.execute('INSERT OR IGNORE INTO scope VALUES(1,?,NULL)', (encode(asdict(self.binding)),))
            owner = db.execute('SELECT owner FROM scope WHERE id=1').fetchone()
            require(owner and owner[0] == encode(asdict(self.binding)), 'wrong local binding')
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='full_restart'").fetchone():
                require(self._restart is not None, 'enrolled FULL database requires its restart binding')
                self._restart.verify_registration(db, readonly=readonly)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def load(self, db):
        row = db.execute('SELECT data FROM session WHERE cid=?', (self.cid,)).fetchone()
        require(row, 'missing conversation')
        s = json.loads(row[0])
        require(s['key'] == self.key)
        return s

    def save(self, db, s):
        require(s['key'] == self.key)
        db.execute('UPDATE session SET data=? WHERE cid=?', (encode(s), self.cid))

    def runtime(self, s):
        require(load_profile(self.root)['source_canon_sha256'] == s['canons'], 'canon changed')
        rt = DivisionRuntime(self.root, namespace=self.binding.namespace, coordinate=s['role'],
                             selected_mode=s['mode'], delivery=s['delivery'],
                             relationship_state=s['relationship'])
        if s['boot']:
            require(s['boot']['coordinate'] == rt.coordinate)
            rt.boot_state.state = deepcopy(s['boot'])
        return rt

    def install(self, *, mode='FULL', delivery='ZIP', stored=None, personal=None):
        s = dict(key=self.key, mode=mode, delivery=delivery, role='GENERAL', version=0,
                 paused=False, exempt=None, boot=None, history=[], changes=[], pending=[],
                 proofs={}, issued=0, head=digest(self.key), active=None, sent={}, personal=personal,
                 canons=load_profile(self.root)['source_canon_sha256'],
                 relationship=new_state(self.binding.namespace, stored_banter=stored))
        s['boot'] = self.runtime(s).boot_state.handle('APPLY', read_and_applied=True)['state']
        with self.transaction(create=True) as db:
            db.execute('INSERT INTO session VALUES(?,?)', (self.cid,encode(s)))
        return self.resume()

    def diagnostic(self, s, grants, tid):
        d = diagnose(self.binding, self.adapter, grants, s['mode'], s['paused'],
                     bool(tid and tid == s['exempt']), self.clock)
        return dict(d, delivery=s['delivery'], scope='BOUND')

    @staticmethod
    def floor(db):
        value = db.execute('SELECT floor FROM scope WHERE id=1').fetchone()[0]
        return json.loads(value) if value else None

    def resume(self):
        with self.transaction(readonly=True) as db:
            s = self.load(db)
            self.runtime(s)
            d = self.diagnostic(s, self.grants(), None)
            if d['read'] == 'AVAILABLE':
                try:
                    snap, _ = latest(self.adapter, self.binding, self.floor(db))
                    d.update(actual_read='OK', version=snap.version)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    d['actual_read'] = 'FAILED'
            return dict(role=s['role'], version=s['version'], diagnostic=d,
                        pending=len(s['pending']), boot=s['boot'], active=bool(s['active']))

    def control(self, expected, *, paused=False, exempt=None):
        require(type(paused) is bool and (exempt is None or text(exempt)))
        with self.transaction() as db:
            s = self.load(db)
            require(s['version'] == expected)
            s.update(paused=paused, exempt=exempt, version=expected+1)
            self.save(db,s)

    def boot(self, event_id, *, event='BOOT', name=None, expected):
        require(text(event_id) and event in ('BOOT','NAME','ANONYMOUS'))
        with self.transaction() as db:
            s = self.load(db)
            if event_id in s['sent']:
                return None
            require(expected == s['version'] and s['active'] is None)
            rt = self.runtime(s)
            r = rt.boot_state.handle(event, name=name)
            s.update(boot=r['state'], version=expected+1)
            s['sent'][event_id] = digest(r['text'])
            self.save(db,s)
            return r['text']

    def transition(self, notice, *, explicit_boot=False):
        require(type(notice) is Notice and type(explicit_boot) is bool)
        with self.transaction() as db:
            s = self.load(db)
            n = asdict(notice)
            if notice.notification in s['proofs']:
                require(s['proofs'][notice.notification] == n, 'changed notification')
                return None
            require(notice.namespace == self.binding.namespace and notice.conversation == self.cid
                    and type(notice.version) is int and notice.version == s['version']
                    and notice.before == s['role'] == 'GENERAL' and notice.after == 'MOTHER'
                    and text(notice.notification) and text(notice.evidence)
                    and type(notice.ordinal) is int and notice.ordinal == s['issued']+1
                    and type(notice.expires) is int and notice.expires > time.time()
                    and self.authorize(self.binding, notice) is True)
            require(self.valid_history(s), 'incomplete source history')
            d = self.diagnostic(s,self.grants(),None)
            if d['read']=='AVAILABLE' and not (s['boot']['pending'] or explicit_boot):
                try:
                    latest(self.adapter, self.binding, self.floor(db))
                    d['actual_read'] = 'OK'
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    d['actual_read'] = 'FAILED'
            old = s['boot']
            rel = new_state(self.binding.namespace, coordinate='MOTHER',
                            relation_evidence_ref=notice.evidence, personal_banter=s['personal'],
                            stored_banter=s['relationship']['stored_banter'])
            change = dict(before=s['role'], after=notice.after, change_at_seq=len(s['history'])+1,
                          version=notice.version, head=s['head'], proof=digest(n))
            s.update(role=notice.after, relationship=rel, version=s['version']+1, boot=None,
                     issued=notice.ordinal, transition_diagnostic=d)
            rt = self.runtime(s)
            rt.boot_state.state.update(canons_applied=old['canons_applied'], booted=old['booted'])
            literal = rt.boot_state.handle('BOOT')['text'] if old['pending'] or explicit_boot else ''
            s.update(boot=rt.boot_state.state)
            s['changes'].append(change)
            s['proofs'][notice.notification] = n
            require(notice.expires > time.time() and self.authorize(self.binding,notice) is True
                    and self.valid_history(s))
            self.save(db,s)
            return literal

    def valid_history(self, s):
        try:
            last, role = digest(self.key), 'GENERAL'
            changes = list(s['changes'])
            if len(changes) != len(s['proofs']):
                return False
            bound = {digest(v):v for v in s['proofs'].values()}
            for i in range(1,len(s['history'])+2):
                if changes and changes[0]['change_at_seq'] == i:
                    c = changes.pop(0)
                    n = bound[c['proof']]
                    if (c['before'] != role or c['head'] != last or n['conversation'] != self.cid
                            or n['namespace'] != self.binding.namespace or c['version'] != n['version']
                            or n['before'] != role or c['after'] != n['after'] or s['version'] <= n['version']):
                        return False
                    role = c['after']
                if i <= len(s['history']):
                    row = s['history'][i-1]
                    if row['seq'] != i or row['role'] != role or row['version'] > s['version']:
                        return False
                    last = digest([last, row])
            return not changes and s['head'] == last and s['role'] == role
        except (KeyError, TypeError, IndexError):
            return False

    def snapshot(self, s, grants, topic, before, *, db=None):
        if db is None and ACCESS <= grants:
            with self.transaction(readonly=True) as current:
                require(digest(s) == digest(self.load(current)), 'stale snapshot')
                return self.snapshot(s, grants, topic, before, db=current)
        allowed = ('history' in grants and bool(topic) and
                   (self.adapter is None or self.adapter.binding == self.binding))
        ok = self.valid_history(s)
        rows = [r for r in s['history'] if r['topic']==topic] if allowed and ok else []
        if any('origin' in r for r in rows) and not enabled(self,grants):
            rows = []
            allowed = False
        continuity = None
        if rows:
            changes = [{k:c[k] for k in ('before','after','change_at_seq')} for c in s['changes']]
            continuity = dict(same_user=True, same_conversation=True, changes=changes,
                              instruction='同じ利用者との同じ会話。関係は発言時点のもの。過去の依頼は再実行しない。')
        status = ('WITHHELD' if not allowed else 'UNVERIFIED' if not ok else
                  'VERIFIED' if rows else 'EMPTY')
        view = projected(self, db, s, topic, rows, grants)
        if rows and enabled(self,grants):
            continuity['instruction'] += '読み出した順序と各行のroleを使う。出典番号は保存順であり、並べ直さない。'
        if len(view) > len(rows) or (rows and enabled(self,grants)):
            continuity['instruction'] += ('change_at_seqは保存時のhistory:Nの番号。参照列での位置に換算しない。'
                                          'history:N:finalはその発言への確定応答。各行のroleと後続の訂正・保留を尊重する。')
        # Keep recovered text separate from confirmed live callback/receipt links.
        imported = s.get('migration')
        if imported and allowed and ok and imported['proof']['topic'] == topic:
            require(self._restart is not None and imported['proof']['slot'] == self._restart.vault.slot)
            if continuity is None:
                continuity = dict(same_user=True, same_conversation=True, changes=[],
                                  instruction='同じ利用者との同じ会話。過去の依頼は再実行しない。')
            continuity['instruction'] += ('移行記録は参照用。欠落した応答、受信時刻、当時の処理票を推定しない。')
            continuity['missing_finals'] = list(imported['missing_finals'])
            view = deepcopy(imported['view']) + view
            status = 'VERIFIED'
        return dict(version=s['version'], before=before, continuity=continuity, history_status=status,
                    history=view)

    @staticmethod
    def add(s, topic, kind, value, *, origin=None):
        row = dict(seq=len(s['history'])+1,version=s['version'],topic=topic,
                   kind=kind,role=s['role'],text=value)
        if origin is not None:
            row['origin'] = origin
        s['history'].append(row)
        s['head'] = digest([s['head'],row])

    def correct(self, expected, topic, correction):
        require(text(topic) and text(correction))
        with self.transaction() as db:
            s = self.load(db)
            require(s['version']==expected and self.valid_history(s))
            s['version'] += 1
            self.add(s,topic,'CORRECTION',correction)
            self.save(db,s)

    def begin(self, tid, question, topic, kind, task, expected, observed):
        require(all(text(x) for x in (tid, question)) and isinstance(topic,str))
        require(type(task) is str or task is None)
        require(kind in ('REQUEST','CORRECTION','AGREED','UNDECIDED','HOLD','OLD_PROPOSAL'))
        fingerprint = digest([tid,question,topic,kind,task])
        with self.transaction() as db:
            s = self.load(db)
            if tid in s['sent']:
                return False
            if s['active']:
                require(s['active']['fingerprint'] == fingerprint, 'unfinished different turn')
                return True
            require(s['version'] == expected)
            d = self.diagnostic(s,self.grants(),tid)
            s['active'] = dict(tid=tid, question=question, topic=topic, kind=kind,
                               opaque_turn=digest([self.key,tid]), task=task, fingerprint=fingerprint,
                               before=(s['changes'][-1]['before'] if s['changes'] and
                                       s['changes'][-1]['change_at_seq']==len(s['history'])+1 else s['role']),
                               diagnostic=d, observed=observed, receipt=None)
            s['exempt'] = None
            self.save(db,s)
        return True

    def process(self, tid):
        with self.transaction(readonly=True) as db:
            s = self.load(db)
            a = s['active']
            if not a or a['receipt']:
                return
            require(a['tid'] == tid)
            grants = self.grants()
            d = self.diagnostic(s,grants,tid)
            d['exempt'] = a['diagnostic']['exempt']
            skip = ('CORE' if s['mode']=='CORE' else 'PAUSED' if s['paused'] else
                    'EXEMPT' if d['exempt'] else 'UNAVAILABLE' if not d['processor'] else
                    'NO_LOCAL' if d['local']!='AVAILABLE' else None)
            floor = self.floor(db)
            local = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',(self.cid,tid)).fetchone()
            number = db.execute('SELECT count(*) FROM journal').fetchone()[0]+1
        row = json.loads(local[0]) if local else dict(conversation_id=self.cid,turn_id=tid,
                    ledger_seq=number, user_verbatim=a['question'], user_turn_observed_at_jst=a['observed'],
                    ledger_appended_at_jst=None)
        if not local and s['pending'] and 'history' in grants:
            prior = s['pending'][0]
            r = prior['receipt']
            prev = prior['final']
            require((r['conversation_id'],r['ledger_seq'],r['turn_id']) ==
                    (self.cid,prev['in_reply_to_ledger_seq'],prev['in_reply_to_turn_id'])
                    and prev['conversation_id']==self.cid)
            if r.get('verified') or r.get('reconciled') or r.get('sync')=='ACK_ONLY':
                row.update(previous_assistant_final=prev, previous_preprocessing_receipt=r)
        # A lost acknowledgement or bad readback can leave a previously
        # delivered pair pending. Never rewrite any prior remote bytes.
        carried_pin = None
        def carried(snap, records):
            nonlocal carried_pin
            if (not {'history','local','read','update'} <= grants
                    or d['update'] != 'AVAILABLE' or self.adapter.binding != self.binding
                    or snap.binding != self.binding or not self.valid_history(s)):
                return 'HOLD'
            receipt = row['previous_preprocessing_receipt']
            final = row['previous_assistant_final']
            number, source = receipt.get('ledger_seq'), receipt.get('turn_id')
            key = (self.cid,number,source)
            sent = s['sent'].get(source,{})
            if (type(number) is not int or not 1 <= number <= len(records)
                    or receipt.get('destination') != asdict(self.binding)
                    or receipt.get('conversation_id') != self.cid
                    or checked_target(final,{key},self.cid) != (key,None)
                    or final.get('status') != 'FULL'
                    or final.get('assistant_verbatim') != sent.get('observed')
                    or encode(sent.get('report',{}).get('receipt')) != encode(receipt)):
                return 'HOLD'
            match = None
            for entry in records:
                a = entry.get('previous_assistant_final')
                b = entry.get('previous_preprocessing_receipt')
                if entry['conversation_id'] != self.cid:
                    if ((isinstance(a,dict) and a.get('conversation_id') == self.cid
                         and a.get('in_reply_to_turn_id') == source)
                            or (isinstance(b,dict) and b.get('conversation_id') == self.cid
                                and b.get('turn_id') == source)):
                        return 'HOLD'
                    continue
                if not ((isinstance(a,dict) and (a.get('in_reply_to_turn_id') == source
                            or a.get('in_reply_to_ledger_seq') == number))
                        or (isinstance(b,dict) and (b.get('turn_id') == source
                            or b.get('ledger_seq') == number))):
                    continue
                if (match is not None or entry['ledger_seq'] <= number
                        or encode(a)!=encode(final) or encode(b)!=encode(receipt)):
                    return 'HOLD'
                match = entry
            with self.transaction(readonly=True) as db:
                for entry in (records[number-1], match):
                    if entry is None: continue
                    saved = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',
                                       (self.cid,entry['turn_id'])).fetchone()
                    if not saved or saved[0] != encode(entry): return 'HOLD'
            if match is None: return 'ABSENT'
            if local: return 'HOLD'
            carried_pin = stamp(snap)
            return 'EXACT'
        def reserve(record):
            with self.transaction() as db:
                live = self.load(db)
                require(live['active'] and live['active']['tid']==tid
                        and live['version']==s['version'] and self.grants()==grants)
                if carried_pin:
                    # Retire this exact queue head atomically with the local
                    # reservation, even if the new turn later loses its own ACK.
                    require(self.floor(db) == floor and live['pending']
                            and encode(live['pending'][0]) == encode(s['pending'][0])
                            and self.adapter.binding == self.binding,
                            'changed supplement binding')
                    live['pending'].pop(0)
                    self.save(db,live)
                    db.execute('UPDATE scope SET floor=? WHERE id=1',(encode(carried_pin),))
                if local:
                    require(json.loads(local[0]) == record, 'reserved turn changed')
                else:
                    record['ledger_appended_at_jst'] = wall()
                    db.execute('INSERT INTO journal VALUES(?,?,?)',(self.cid,tid,encode(record)))
            # Never backdate the database commit. A restarted process can
            # establish only when it saw an existing durable row.
            return ({'local_existing_checked_at_jst':wall()} if local
                    else {'local_commit_at_jst':wall()})
        if skip:
            receipt = dict(sync=skip,local=False,readback='NOT_RUN',ack=False,diagnostic=d)
        else:
            adapter = self._restart.guarded_adapter(tid) if self._restart else self.adapter
            receipt = commit(adapter,self.binding,floor,row,d,reserve,carried=carried)
        if self._restart:
            self._restart.verify_receipt(receipt)
        receipt.update(conversation_id=self.cid, turn_id=tid, append=receipt['local'],
                       user_turn_observed_at_jst=a['observed'],
                       ledger_appended_at_jst=row['ledger_appended_at_jst'] if receipt['local'] else None)
        if receipt['ack']:
            receipt['readback_state'] = ('VERIFIED' if receipt['readback']=='MATCH'
                                         else receipt['readback'])
            if receipt['readback'] in ('FAILED','MISMATCH'):
                receipt.update(readback_resolved_at_jst=wall())
        else:
            # Absence of a write acknowledgement is distinct from a proven
            # byte-for-byte match on a fresh read. Preserve the raw outcome.
            match = receipt.get('verified') or receipt.get('reconciled')
            if match:
                receipt.update(sync_state='RECONCILED',sync_resolved_at_jst=wall(),
                               reconciliation_version=match['version'],
                               reconciliation_sha256=match['digest'],
                               reconciliation_bytes=match['size'])
            else:
                receipt.update(sync_resolved_at_jst=wall(),sync_state='CONFLICT'
                               if receipt['sync']=='CONFLICT' else 'FAILED')
        with self.transaction() as db:
            live = self.load(db)
            require(live['active'] and live['active']['tid']==tid)
            if live['active']['receipt']:
                return
            current = self.floor(db)
            pin = receipt.get('verified') or receipt.get('reconciled')
            if pin and (current is None or pin['version'] > current['version']):
                db.execute('UPDATE scope SET floor=? WHERE id=1',(encode(pin),))
            if ('previous_assistant_final' in row and (pin or receipt['sync']=='ACK_ONLY')
                    and live['pending'] and live['pending'][0]['final']==row['previous_assistant_final']):
                live['pending'].pop(0)
            live['active']['receipt'] = receipt
            self.save(db,live)

    def _prior_unconfirmed(self, db, state, grants, receipt):
        """Count distinct host-confirmed local records. No inference about remote absence."""
        if (not {'history', 'local', 'read'} <= grants or self.adapter is None
                or self.adapter.binding != self.binding or not self.valid_history(state)
                or receipt.get('destination') != asdict(self.binding)
                or not (receipt.get('verified') or receipt.get('reconciled')
                        or receipt.get('sync') == 'ACK_ONLY')):
            return 0
        count = 0
        for tid, sent in state['sent'].items():
            if not isinstance(sent, dict) or tid == receipt['turn_id']:
                continue
            pair = sent.get('local_supplement')
            if not isinstance(pair, dict):
                continue
            r, final, report = pair.get('receipt'), pair.get('final'), sent.get('report')
            if (not isinstance(r, dict) or not isinstance(report, dict)
                    or not isinstance(final, dict) or r != report.get('receipt')
                    or r.get('local') is not True or r.get('verified') or r.get('reconciled')
                    or r.get('sync') in ('VERIFIED', 'ALREADY_PRESENT', 'ACK_ONLY')
                    or r.get('destination') != asdict(self.binding)
                    or r.get('conversation_id') != self.cid or r.get('turn_id') != tid
                    or type(r.get('ledger_seq')) is not int or r['ledger_seq'] < 1
                    or final.get('status') != 'FULL' or final.get('assistant_verbatim') != sent.get('observed')
                    or final.get('sha256_utf8') != report.get('confirmed_sha256')):
                continue
            key = (self.cid, r['ledger_seq'], tid)
            if checked_target(final, {key}, self.cid)[1]:
                continue
            saved = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?', (self.cid, tid)).fetchone()
            if saved:
                row = json.loads(saved[0])
                if (row.get('conversation_id'), row.get('ledger_seq'), row.get('turn_id')) == key:
                    count += 1
        return count

    def _route(self, db, live, ticket, result, body, grants, route):
        """Route is a pure final-frame transformation. No external sends under the lock."""
        tid = ticket['tid']
        r = result['receipt']
        require(result['version'] == live['version'] and result['after'] == live['role'])
        require(result['turn_token'] == digest([self.key, tid]))
        require(review_confirmed(live['mode'],result), 'FULL MAGI receipt missing before release')
        def same_history():
            return result.get('history_digest') == digest(
                self.snapshot(live, grants, ticket['topic'], ticket['before'],db=db))
        require(same_history(), 'history changed before route')
        require(not r.get('destination') or r['destination'] == asdict(self.binding))
        if r['local']:
            saved = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',
                               (self.cid, tid)).fetchone()
            require(saved and json.loads(saved[0])['ledger_seq'] == r['ledger_seq'])
        limit = result['review'] in ('INVALID', 'DISABLED', 'UNAVAILABLE')
        accepted = freeze(self.key, self.cid, tid, live['version'], r, body, limited=limit)
        require(accepted.frame.text == result['prepared_response']
                and accepted.sha256 == result['prepared_sha256']
                and accepted.body_sha256 == result['body_sha256']
                and accepted.frame.header == result['first_line']+'\n\n')
        try:
            outgoing = route(accepted.frame) if route is not None else accepted.frame
            checked_text, outcome = prepare_send(accepted, outgoing)
        except DeliveryHold as error:
            # This state is retryable without repeating a single previous stage.
            ticket.setdefault('blocked_frames', []).append(str(error))
            ticket['held'] = dict(result=result, body=body, grants=sorted(grants))
            self.save(db, live)
            return dict(delivery='HELD', reason=str(error), emitted=False)
        require(grants == self.grants() and result['sources'] == load_profile(self.root)['source_canon_sha256'])
        # Revalidate even after a transport hold or an intervening host callback.
        if result.get('restore_binding') is not None:
            require(self.continuity is not None and 'history' in grants, 'restore access')
            current = self.continuity.prepare(tid, [ticket['topic']])
            require(digest(current) == result['restore_binding'], 'restore changed before send')
        if result.get('evidence_binding') is not None:
            require(self.evidence is not None, 'evidence service unavailable')
            final_evidence = self.evidence(self.key, tid, ticket['topic'])
            require(digest(final_evidence)==result['evidence_binding'], 'evidence changed before send')
        require(same_history() and grants == self.grants(), 'history changed before release')
        result.update(delivery=outcome, prepared_response=checked_text,
                      released_sha256=digest(checked_text.encode()), pre_send_checked=True,
                      prior_holds=ticket.get('blocked_frames', []), final_observation='PENDING')
        live['sent'][tid] = dict(report=deepcopy(result), topic=ticket['topic'], observed=None,
                                 fingerprint=ticket['fingerprint'])
        live['version'] += 1
        live['active'] = None
        if self.valid_history(live):
            self.add(live, ticket['topic'], ticket['kind'], ticket['question'])
        self.save(db, live)
        return result

    def dispatch(self, tid, question, *, expected=None, generator, inspect, reviewer=None, route=None,
                 topic='', kind='REQUEST', task=None, full=False, review_enabled=True, _resume_pin=None):
        """An enrolled FULL session restores and pins its version inside the host lease."""
        if self._restart is None:
            require(expected is not None, 'expected version required')
        handler = self._restart.dispatch if self._restart else self._dispatch
        return handler(tid, question, expected=expected, generator=generator, inspect=inspect,
                       reviewer=reviewer, route=route, topic=topic, kind=kind, task=task,
                       full=full, review_enabled=review_enabled, _resume_pin=_resume_pin)

    def _dispatch(self, tid, question, *, expected, generator, inspect, reviewer=None, route=None,
                  topic='', kind='REQUEST', task=None, full=False, review_enabled=True, _resume_pin=None):
        """One normal turn. Retry the same turn after a stale generation or restart."""
        observed = wall()
        if not self.begin(tid,question,topic,kind,task,expected,observed):
            return None
        with self.transaction() as db:
            live = self.load(db)
            ticket = live['active']
            if tid in live['sent']:
                return None
            if _resume_pin is not None:
                require(digest(live)==_resume_pin['basis'], 'resume state changed')
            elif ticket.get('receipt') and 'coordinate_resume' in self.grants():
                from peos_ordered_resume import eligible
                require(eligible(self) is None, 'use coordinated startup')
            held = ticket.get('held')
            if held:
                grants = self.grants()
                if (review_confirmed(live['mode'],held['result'])
                        and held['result']['version'] == live['version'] and sorted(grants) == held['grants']
                        and self.continuity is None and self.evidence is None
                        and held['result'].get('history_digest') ==
                            digest(self.snapshot(live,grants,topic,ticket['before'],db=db))
                        and held['result']['receipt'].get('prior_local_unconfirmed', 0)
                            == self._prior_unconfirmed(db, live, grants, ticket['receipt'])
                        and not held['result'].get('restore_binding') and not held['result'].get('evidence_binding')):
                    return self._route(db, live, ticket, held['result'], held['body'], grants, route)
                # Correction or permission change invalidates both body and derived review.
                del ticket['held']
                self.save(db, live)
        self.process(tid)
        for attempt in range(2):
            with self.transaction(readonly=True) as db:
                s = self.load(db)
                a = s['active']
                if not a:
                    return None
                require(a['tid']==tid)
                grants = self.grants()
                snapshot = self.snapshot(s,grants,topic,a['before'],db=db)
                if _resume_pin is not None:
                    require(not attempt and digest(s)==_resume_pin['basis']
                            and digest(snapshot)==_resume_pin['view'], 'resume basis changed')
                prior = self._prior_unconfirmed(db, s, grants, a['receipt'])
                token = digest(s)
            receipt = deepcopy(a['receipt'])
            if prior:
                receipt['prior_local_unconfirmed'] = prior
            rt = self.runtime(s)
            restore = None
            if self.continuity is not None:
                require('history' in grants, 'no correction permission')
                restore = self.continuity.prepare(tid,[topic])
            facts = None
            if self.evidence is not None:
                facts = deepcopy(self.evidence(self.key,tid,topic))
                require(isinstance(facts,dict) and facts and all(isinstance(v,dict) for v in facts.values()),
                        'unavailable evidence scope')
            guard = CallbackGuard(self, snapshot, grants)
            context = prepare(self.root,rt,snapshot,a,receipt,guard.wrap(reviewer),full=full,
                              review_enabled=review_enabled and rt.configuration['full_magi_default'],
                              restore=restore, evidence=facts)
            if guard.invalid:
                continue
            if restore is not None:
                self.continuity.check(restore)
            try:
                result = generate(context,receipt,self.clock,guard.wrap(generator),guard.wrap(inspect))
            except AccessChanged:
                continue
            if restore is not None:
                result['restore_binding'] = digest(restore)
            if facts is not None:
                result['evidence_binding'] = digest(facts)
            with self.transaction() as db:
                live = self.load(db)
                if tid in live['sent']:
                    return None
                if (token!=digest(live) or grants!=self.grants()
                        or load_profile(self.root)['source_canon_sha256'] != result['sources']):
                    continue
                result.update(receipt=receipt, version=s['version'], before=a['before'], after=s['role'],
                              history_status=snapshot['history_status'], history_digest=digest(snapshot),
                              regenerated=bool(attempt), confirmed_sha256=None)
                if _resume_pin is not None:
                    result['resume_pin'] = deepcopy(_resume_pin)
                body = result.pop('_accepted_body')
                return self._route(db, live, live['active'], result, body, grants, route)
        raise ValueError('state changed during generation')

    def confirm(self, tid, final, *, displayed=None):
        """A host-observed final, never inferred from a prepared candidate."""
        if self._restart:
            return self._restart.confirm(tid, final, displayed=displayed)
        return self._confirm(tid, final, displayed=displayed)

    def _confirm(self, tid, final, *, displayed=None):
        require(text(final))
        with self.transaction() as db:
            s = self.load(db)
            return self._record_confirmed(db,s,tid,final,displayed)

    def _record_confirmed(self,db,s,tid,final,displayed,*,captured_at=None):
        """Caller owns the write transaction. Never replay a prepared body."""
        sent = s['sent'][tid]
        if sent['observed'] is not None:
            require(sent['observed']==final, 'keep first final; corrections are separate turns')
            return False
        report = sent['report']
        r = report['receipt']
        sent['observed'] = final
        report.update(final_observation='MATCH' if final==report['prepared_response'] else 'POST_SEND_MISMATCH',
                      confirmed_sha256=digest(final.encode()), confirmed_first_line=final.splitlines()[0],
                      matched=final==report['prepared_response'],
                      actual_client_display='UNOBSERVED' if displayed is None
                      else 'MATCH' if displayed==final else 'DIFFERENT')
        s['version'] += 1
        prev = visible_reply(r,final,wall() if captured_at is None else captured_at) if r['local'] else None
        origin = None
        if self.valid_history(s):
            if prev and sent['topic'] and enabled(self,self.grants()):
                origin = pin(self,db,s,tid,prev)
            self.add(s,sent['topic'],'ASSISTANT',final,origin=origin)
        if r['local']:
            if r.get('verified') or r.get('reconciled') or r.get('sync')=='ACK_ONLY':
                s['pending'].append(dict(receipt=r,final=prev))
            else:
                # A local-only sequence is never a reference into a different ledger.
                sent['local_supplement'] = dict(receipt=r,final=prev)
        if origin is not None:
            require(enabled(self,self.grants()), 'order access changed')
        self.save(db,s)
        return deepcopy(report)

    def archive_ends(self, destination):
        """Deposit only host-confirmed endpoints before changing contexts.
        The independent sink is host-owned. Preserve pending until the next
        ledger write so normal history is not lost. No synthetic input turn.
        """
        rights=self.grants()
        require({'history','local','read','update'}<=rights and self.adapter
                and self.adapter.binding==self.binding, 'archive rights')
        with self.transaction() as db:
            state=self.load(db)
            snap,rows=latest(self.adapter,self.binding,self.floor(db))
            out=[]
            for pair in state['pending']:
                r,a=pair['receipt'],pair['final']
                seq=r['ledger_seq']
                require(type(seq) is int and 0<seq<=len(rows))
                row=rows[seq-1]
                rec=state['sent'][r['turn_id']]
                raw=a['assistant_verbatim']
                require((r['conversation_id'],seq,r['turn_id'])==
                        (row['conversation_id'],row['ledger_seq'],row['turn_id'])==
                        (self.cid,a['in_reply_to_ledger_seq'],a['in_reply_to_turn_id']))
                require(a['conversation_id']==self.cid and a['status']=='FULL' and
                        a['source']=='VISIBLE_CONVERSATION_FINAL' and raw==rec['observed']
                        and digest(raw.encode())==a['sha256_utf8']==rec['report']['confirmed_sha256']
                        and r==rec['report']['receipt'] and r['destination']==asdict(self.binding))
                require(row==json.loads(db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',
                                        (self.cid,r['turn_id'])).fetchone()[0]))
                payload=dict(pair=pair,binding=asdict(self.binding),target=digest(row))
                ref=digest([asdict(self.binding),self.cid,seq,r['turn_id']])
                require(rights==self.grants() and self.adapter.binding==self.binding)
                require(destination.deposit(self.binding,ref,deepcopy(payload))==digest(payload),
                        'archive acknowledgement differs')
                require(destination.read(self.binding,ref)==payload,'archive readback differs')
                out.append(ref)
            return out

# Part of the scoped PEOS host interface.

# PEOS reference runtime. The host supplies permissions and durable storage.
