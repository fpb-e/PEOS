"""An explicit, append-only transcript migration on a verified snapshot.

This module does not confer write permission. The caller authenticates the
conversation and pins a specific byte prefix and provider version. No prior
clock, MAGI, release receipt or display acknowledgement is synthesized.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from peos_clock_receipt import wall
from peos_reply_evidence import visible_reply

KIND = 'FULL_TRANSCRIPT_MIGRATION'


def _need(ok, why='unverified transcript migration'):
    if not ok:
        raise ValueError(why)


def _text(value):
    return type(value) is str and bool(value.strip())


def _enc(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode()


def _hash(value):
    return sha256(value if type(value) is bytes else _enc(value)).hexdigest()


def kind(row):
    meta = row.get('typed_delta')
    return meta.get('kind') if type(meta) is dict else None


def _clock(stamp):
    _need(_text(stamp))
    value = datetime.fromisoformat(stamp)
    _need(value.utcoffset() == timedelta(hours=9))
    return value


def _validate_events(events):
    _need(type(events) is list and 0 < len(events) <= 4096)
    for event in events:
        _need(type(event) is dict and {'user','assistant'} <= set(event) <=
              {'user','assistant','attachments','source_timestamp_utc','out_of_order_after_seq'})
        _need(_text(event['user']) and (event['assistant'] is None or _text(event['assistant'])))
        if 'attachments' in event:
            _need(type(event['attachments']) is list and all(_text(x) for x in event['attachments']))
        if 'source_timestamp_utc' in event:
            s = event['source_timestamp_utc']
            _need(_text(s) and s.endswith('Z') and datetime.fromisoformat(s).utcoffset()==timedelta(0))
        if 'out_of_order_after_seq' in event:
            _need(type(event['out_of_order_after_seq']) is int and event['out_of_order_after_seq']>0)


def _row(cid, version, base, prior, batch, count, index, event, captured, appended):
    tid = 'full_recovery_'+_hash([cid,base,batch,index])
    info = dict(kind=KIND, index=index, count=count, base_version=version,
                base_sha256=base, batch_sha256=batch, source='VISIBLE_CONVERSATION',
                original_sync='NO_CONFIRMED_RECORD', clock_policy='NO_INFERRED_INGRESS',
                observed_timestamp_is_send_time=False,
                answer_status='UNAVAILABLE' if event['assistant'] is None else 'VISIBLE_FINAL')
    for key in ('attachments','source_timestamp_utc','out_of_order_after_seq'):
        if key in event:
            info[key] = event[key]
    if 'source_timestamp_utc' in event:
        info['timestamp_origin']='CONVERSATION_HISTORY_METADATA_NOT_PEOS_INGRESS'
    row = dict(record_type='turn_time',schema_version='1.2',conversation_id=cid,
               ledger_seq=prior+index,turn_id=tid,idempotency_key=cid+'/'+tid,
               user_verbatim=event['user'],user_turn_observed_at_jst=None,precision=None,
               strict_ingress_verified=False,observation_source='UNAVAILABLE',
               ledger_appended_at_jst=appended,typed_delta=info,
               previous_receipt_status='RECOVERY_START' if index==1 else 'SAME_RECOVERY',
               previous_preprocessing_receipt=None,previous_assistant_final=None,
               recovered_assistant_final=None)
    if event['assistant'] is not None:
        row['recovered_assistant_final'] = dict(visible_reply(row,event['assistant'],captured),
            in_reply_to_idempotency_key=row['idempotency_key'],
            captured_during='OWNER_AUTHORIZED_RECOVERY',original_delivery_at_jst=None,
            actual_client_display='UNOBSERVED')
    return row


def _snapshot(raw):
    _need(type(raw) is bytes and raw.endswith(b'\n'))
    rows, prefixes, total, h = [], [], 0, sha256()
    for b in raw[:-1].split(b'\n'):
        before = h.hexdigest()
        h.update(b+b'\n')
        total += len(b)+1
        rows.append(json.loads(b))
        prefixes.append((before,h.hexdigest(),total))
    return rows,prefixes


def _event(row):
    a = row['recovered_assistant_final']
    delta = row['typed_delta']
    return dict(user=row['user_verbatim'],assistant=a['assistant_verbatim'] if a is not None else None,
                **{k:delta[k] for k in ('attachments','source_timestamp_utc','out_of_order_after_seq') if k in delta})


def validate_batch(rows,prefixes,i,version=None):
    """Validate a whole exact interval. Only its first row consumes a version."""
    try:
        delta = rows[i]['typed_delta']
        k,count,v = (delta[x] for x in ('index','count','base_version'))
        _need(all(type(x) is int for x in (k,count,v)) and 1<=k<=count<=4096
              and v>=0 and 0<=i-k and i-k+count<len(rows)
              and (version is None or type(version) is int and version==v+int(k>1)))
        j=i-k
        prev=rows[j]
        cid,prior=prev['conversation_id'],prev['ledger_seq']
        _need(_text(cid) and type(prior) is int and prior>0)
        base=prefixes[j][1]
        interval=rows[j+1:j+count+1]
        events=[_event(r) for r in interval]
        _validate_events(events)
        batch=_hash(events)
        _need(not any(kind(r)==KIND and r.get('conversation_id')==cid and
                      r['typed_delta'].get('batch_sha256')==batch for r in rows[:j+1]))
        last=prev.get('ledger_appended_at_jst')
        for n,(row,event) in enumerate(zip(interval,events),1):
            captured=(row['recovered_assistant_final'] or {}).get('captured_at_jst')
            stamp=row['ledger_appended_at_jst']
            _need(last is None or _clock(last)<=_clock(stamp))
            if captured is not None:
                _need((last is None or _clock(last)<=_clock(captured)) and _clock(captured)<=_clock(stamp))
            check=_row(cid,v,base,prior,batch,count,n,event,captured,stamp)
            _need(_enc(row)==_enc(check),'edited recovery record')
            last=stamp
        return k==1
    except (KeyError,TypeError,IndexError,AttributeError,OverflowError) as exc:
        raise ValueError('malformed migration') from exc


def verify_tail(raw,base_version,cid,events):
    _validate_events(events)
    rows,prefs=_snapshot(raw)
    j=len(rows)-len(events)
    _need(j>=1 and rows[-1].get('conversation_id')==cid and kind(rows[-1])==KIND)
    _need(validate_batch(rows,prefs,j,base_version) and
          rows[-1]['typed_delta']['count']==len(events) and
          [_event(r) for r in rows[j:]]==events)
    return raw[:prefs[j-1][2]]


def build_batch(raw,base_version,cid,events,*,authorize):
    _need(authorize is True and type(base_version) is int and base_version>=0 and _text(cid))
    _validate_events(events)
    rows,prefs=_snapshot(raw)
    prev=rows[-1]
    _need(prev.get('conversation_id')==cid and type(prev.get('ledger_seq')) is int and
          prev['ledger_seq']>0 and _text(prev.get('turn_id')), 'wrong conversation head')
    batch=_hash(events)
    _need(not any(kind(r)==KIND and r.get('conversation_id')==cid and
                  r['typed_delta'].get('batch_sha256')==batch for r in rows),'replayed transcript')
    out=bytearray(raw)
    for n,event in enumerate(events,1):
        row=_row(cid,base_version,prefs[-1][1],prev['ledger_seq'],batch,len(events),n,event,wall(),wall())
        out.extend(_enc(row)+b'\n')
    target=bytes(out)
    _need(verify_tail(target,base_version,cid,events)==raw)
    return target
