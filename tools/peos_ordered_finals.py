"""Trusted normal callbacks. Record their origin on append and rebuild only the read view."""
from collections import defaultdict
from datetime import datetime
import json

from peos_endpoint_resume import NEED, _bound, _target, _require, _validate
from peos_reply_evidence import checked_target, is_observation, turn_key, visible_reply
from peos_scoped_ledger import digest, encode
from peos_clock_receipt import wall

ORDER = NEED | {'integrate_late','order_finals'}


def enabled(session, grants):
    return (ORDER <= grants and session.adapter is not None
            and session.adapter.binding == session.binding)


def check_body(report, observed, body):
    matches = body == report['prepared_response']
    _require(observed == body and report['confirmed_sha256'] == digest(body.encode())
             and report['matched'] is matches and report['confirmed_first_line'] == body.splitlines()[0]
             and report['final_observation'] == ('MATCH' if matches else 'POST_SEND_MISMATCH'),
             'inconsistent confirmation')


def link(key, evidence, seq):
    return dict(turn=key['turn_id'], parent=key['history_seq'], target=digest(key),
                recorded=evidence['captured_at_jst'], evidence=digest(evidence), seq=seq)


def pin(session, db, state, tid, evidence):
    """Cover the relationship with the same history head as the new assistant row."""
    key = _bound(session, db, state, tid)
    report = state['sent'][tid]['report']
    verify(report['receipt'], evidence)
    return link(key, evidence, len(state['history'])+1)


def verify(receipt, evidence):
    point = turn_key(receipt)
    _require(checked_target(evidence,{point},point[0]) == (point,None)
             and evidence['status'] == 'FULL' and evidence.get('role','assistant') == 'assistant',
             'missing confirmation')
    start = receipt.get('response_started_at_jst_iso')
    _require(is_observation(start) and datetime.fromisoformat(start)
             < datetime.fromisoformat(evidence['captured_at_jst']) <= datetime.fromisoformat(wall()),
             'invalid callback time')


def legacy_evidence(session, db, state, unbound):
    """Only accept the exact confirmed final/receipt pair, even after queue drain."""
    found = {}
    def consider(pair):
        if not isinstance(pair,dict):
            return
        r, f = pair.get('receipt'), pair.get('final')
        if not isinstance(r,dict) or not isinstance(f,dict):
            return
        tid = r.get('turn_id')
        if tid not in unbound and f.get('in_reply_to_turn_id') not in unbound:
            return
        _require(tid in unbound and encode(r) == encode(unbound[tid]['report']['receipt']),
                 'unmatched legacy receipt')
        verify(r, f)
        _require(tid not in found or encode(found[tid]) == encode(f), 'conflicting legacy records')
        found[tid] = f
    for pair in state['pending']:
        consider(pair)
    for sent in unbound.values():
        consider(sent.get('local_supplement'))
    for raw, in db.execute('SELECT row FROM journal WHERE cid=?',(session.cid,)):
        row = json.loads(raw)
        consider(dict(receipt=row.get('previous_preprocessing_receipt'),
                      final=row.get('previous_assistant_final')))
    _require(found.keys() == unbound.keys(), 'legacy evidence incomplete')
    return found


def normal_links(session, db, state, topic, rows, grants):
    """Validate a one-to-one relation before moving any row. Do not infer by arrival."""
    if not rows or not enabled(session, grants):
        return {}, set()
    _require(db is not None and enabled(session,session.grants()),'order access')
    by_version = defaultdict(list)
    for item in state['history']:
        by_version[item['version']].append(item)
    events = {tid:s for tid,s in state['sent'].items() if isinstance(s,dict)
              and s.get('topic')==topic and s.get('observed') is not None and 'late_final' not in s}
    assigned, moved, missing = {}, set(), []

    def place(row,tid,evidence,marker):
        _require(tid in events, 'duplicate or invalid source')
        sent = events.pop(tid)
        report = sent['report']
        key = _target(session,db,state,tid,by_version.get(report['version']+1,()))
        origin = key['history_seq']
        _require(type(origin) is int and 0 < origin < row['seq'] and origin not in assigned
                 and row['version'] > key['version']+1 and row['seq'] not in moved,
                 'ambiguous history position')
        verify(report['receipt'],evidence)
        check_body(report,sent['observed'],row['text'])
        _require(row['text']==evidence['assistant_verbatim'], 'wrong callback text')
        if marker is not None:
            _require(encode(marker)==encode(link(key,evidence,row['seq'])), 'wrong callback target')
        _require('recovery_reply' not in sent or 'recovery' in sent, 'missing recovery record')
        if 'recovery' in sent:
            rec = sent['recovery']
            original = sent.get('recovery_reply',evidence)
            event = dict(target=key,phase='FINAL_COMMITTED',message_id=rec['message_id'],reply=original)
            _require(is_observation(rec['recovered_at']) and datetime.fromisoformat(rec['recovered_at'])
                     <= datetime.fromisoformat(wall()), 'invalid recovery time')
            _validate(event,key,report['receipt'],rec['recovered_at'])
            _require(rec['event_digest']==digest(event) and rec['observed_at']==evidence['captured_at_jst']
                     and all(original.get(k)==v for k,v in evidence.items()),
                     'conflicting recovered event')
        assigned[origin] = dict(source='history:'+str(row['seq']),kind='ASSISTANT',
                                role=key['role'],text=row['text'])
        moved.add(row['seq'])

    for row in rows:
        if row['kind'] != 'ASSISTANT':
            _require('origin' not in row,'unexpected callback marker')
            continue
        if 'origin' not in row:
            missing.append(row)
            continue
        marker = row['origin']
        _require(type(marker) is dict and marker.get('turn') in events,'missing callback')
        tid = marker['turn']
        evidence = visible_reply(events[tid]['report']['receipt'],row['text'],marker['recorded'])
        place(row,tid,evidence,marker)

    _require(len(missing)==len(events),'unresolved normal confirmations')
    if missing:
        proofs = legacy_evidence(session,db,state,events)
        # Old rows have no origin. A text match alone is never sufficient.
        by_body = defaultdict(list)
        for tid,f in proofs.items():
            by_body[f['sha256_utf8']].append(tid)
        for row in missing:
            candidates = by_body[digest(row['text'].encode())]
            _require(len(candidates)==1,'ambiguous legacy confirmation')
            tid = candidates[0]
            place(row,tid,proofs[tid],None)
    _require(not events and enabled(session,session.grants()),'order changed')
    return assigned,moved

# PEOS reference runtime. The host supplies permissions and durable storage.
