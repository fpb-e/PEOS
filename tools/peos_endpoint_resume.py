"""Opt-in trusted host bridge. A prepared body is never evidence of delivery.

The adapter supplies a unique final by a durable, authenticated host lookup.
The host, not a model, owns this capability. These checks do not provide
transport authentication or a device observation. Recovery never sends.
"""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
import json
import sqlite3
from peos_reply_evidence import checked_target, is_observation, turn_key
from peos_scoped_ledger import digest, encode
from peos_clock_receipt import wall

NEED=frozenset(('session','local','history','read','final_history'))

def _require(ok, reason):
    if not ok: raise ValueError(reason)

def _granted(session,source=None):
    _require(NEED <= session.grants(),'no final history access')
    _require(session.adapter is not None and session.adapter.binding==session.binding,'ledger target')
    if source is not None:
        _require(source.binding==session.binding,'wrong host source')

def _bound(session,db,live,tid):
    _require(type(tid) is str and tid.strip() and session.valid_history(live),'invalid history')
    return _target(session,db,live,tid)


def _target(session,db,live,tid,points=None):
    """Caller has already verified the complete history in this transaction."""
    _require(type(tid) is str and tid.strip(),'invalid turn')
    sent=live['sent'][tid]
    report=sent['report']
    receipt=report['receipt']
    cid,num,turn=turn_key(receipt)
    _require(cid==session.cid and turn==tid and type(num) is int,'turn')
    _require(receipt.get('local') is True and receipt.get('destination')==asdict(session.binding),'local record')
    _require(report['turn_token']==digest([session.key,tid]) and report['pre_send_checked'] is True,'send record')
    _require(report['released_sha256']==report['prepared_sha256']==digest(report['prepared_response'].encode()),'prepared digest')
    _require(type(report['version']) is int and live['version']>report['version'],'generation')
    row=db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',(cid,tid)).fetchone()
    _require(row,'journal absent')
    src=json.loads(row[0])
    _require(turn_key(src)==(cid,num,turn) and
             src['ledger_appended_at_jst']==receipt['ledger_appended_at_jst'] and
             src['user_turn_observed_at_jst']==receipt['user_turn_observed_at_jst'],'source')
    if points is None:
        points=[v for v in live['history'] if v['version']==report['version']+1]
    _require(len(points)==1 and points[0]['version']==report['version']+1 and points[0]['text']==src['user_verbatim']
             and points[0]['role']==report['after'] and points[0]['kind']!='ASSISTANT'
             and points[0]['topic']==sent['topic'],'history position')
    return dict(binding=asdict(session.binding),conversation_id=cid,turn_id=tid,ledger_seq=num,
                version=report['version'],session=session.key,row_digest=digest(src),
                receipt_digest=digest(receipt),release_digest=report['released_sha256'],
                role=report['after'],history_seq=points[0]['seq'])

def ticket(session,tid):
    """Pin this exact operation before delivery. No candidate text in this key."""
    _granted(session)
    with session.transaction(readonly=True) as db:
        target=_bound(session,db,session.load(db),tid)
        _granted(session)
        return target

def _validate(event,key,receipt,now):
    _require(type(event) is dict and set(event)=={'target','phase','message_id','reply'},'envelope')
    _require(encode(event['target'])==encode(key) and event['phase']=='FINAL_COMMITTED','target or phase')
    _require(type(event['message_id']) is str and event['message_id'].strip(),'host message')
    f=event['reply']
    point=turn_key(receipt)
    _require(checked_target(f,{point},point[0])==(point,None) and f.get('status')=='FULL','incomplete final')
    _require(f.get('role','assistant')=='assistant' and f.get('channel','final')=='final','channel')
    start=receipt.get('response_started_at_jst_iso')
    _require(is_observation(start) and datetime.fromisoformat(start)<datetime.fromisoformat(f['captured_at_jst'])<=datetime.fromisoformat(now),'time')

def recover(session,tid,source):
    """Call on reopen before handling more input; retry is safe after another crash.

    Late replies are linked to their original turn only. They never become the
    newest answer in another topic, user role or transaction.
    """
    try:
        _granted(session,source)
        key=ticket(session,tid)
        _granted(session,source)
        rows=deepcopy(source.lookup(deepcopy(key)))
        _granted(session,source)
        if type(rows) is not list or len(rows)>1:
            return dict(status='HELD',reason='ambiguous result')
        if not rows: return dict(status='PENDING',reason='no durable host final')
        event=rows[0]
        with session.transaction() as db:
            live=session.load(db)
            _granted(session,source)
            _require(encode(_bound(session,db,live,tid))==encode(key),'binding changed')
            sent=live['sent'][tid]
            report=sent['report']
            now=wall()
            _validate(event,key,report['receipt'],now)
            f=event['reply']
            text=f['assistant_verbatim']
            marker=dict(event_digest=digest(event),message_id=event['message_id'],
                        observed_at=f['captured_at_jst'],recovered_at=now)
            for other,record in live['sent'].items():
                if other!=tid and isinstance(record,dict):
                    _require(record.get('recovery',{}).get('message_id')!=event['message_id'],'host id reused')
            if sent['observed'] is not None:
                _require(sent['observed']==text and report['confirmed_sha256']==f['sha256_utf8'],'different first final')
                if 'recovery' in sent:
                    _require(sent['recovery']['event_digest']==marker['event_digest'],'different host event')
                return dict(status='ALREADY')
            _require(report['final_observation']=='PENDING','not pending')
            _granted(session,source)
            sent['recovery']=marker
            late=(live['version']!=key['version']+1 or live['active'] is not None or
                  len(live['history'])!=key['history_seq'] or live['role']!=key['role'])
            if late:
                # Local evidence only. Do not splice late text into the current chain.
                sent['late_final']=deepcopy(f)
                sent['observed']=text
                report.update(final_observation='MATCH' if text==report['prepared_response'] else 'POST_SEND_MISMATCH',
                              matched=text==report['prepared_response'],confirmed_sha256=f['sha256_utf8'],
                              confirmed_first_line=text.splitlines()[0],actual_client_display='UNOBSERVED',
                              recovery_scope='LATE_EVIDENCE_ONLY')
                session.save(db,live)
                status='ARCHIVED_LATE'
            else:
                if {'order_finals','integrate_late'} <= session.grants():
                    sent['recovery_reply'] = deepcopy(f)
                session._record_confirmed(db,live,tid,text,None,captured_at=f['captured_at_jst'])
                status='RECOVERED'
            _granted(session,source)
            return dict(status=status,observation=report['final_observation'],display='UNOBSERVED')
    except (OSError,sqlite3.Error,ValueError,TypeError,AttributeError,KeyError,IndexError,OverflowError):
        return dict(status='HELD',reason='authority, storage or final evidence unavailable or inconsistent')

def resume_pending(session,source):
    """Host startup hook, called before the next input. No resubmission or new turn."""
    _granted(session,source)
    with session.transaction(readonly=True) as db:
        live=session.load(db)
        _require(session.valid_history(live),'invalid history')
        pending=[(v['report']['version'],tid) for tid,v in live['sent'].items()
                 if isinstance(v,dict) and v.get('observed') is None
                 and v['report'].get('final_observation')=='PENDING'
                 and v['report']['receipt'].get('local') is True]
    return {tid:recover(session,tid,source) for _,tid in sorted(pending)}

# PEOS reference runtime. The host supplies permissions and durable storage.
