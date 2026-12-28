"""CM-002/006. Capture-format text host, one authorized destination per store.
No platform hooks or inferred finals. A caller invokes ready before dispatch
and archive only after an independent final observation, even on mismatch.
"""
import json
import re
from peos_cm002 import _capture, _clocks, _order, inspect_sync, sha, stamp, canonical
from peos_reply_evidence import checked_target, turn_key
from peos_sync_claims import status_claim, inspect_prose


def require(ok, why):
    if not ok:
        raise ValueError(why)


def anchor(data, receipt, library_id, version):
    """Bind the acknowledged snapshot using IDs and exact bytes, not row offset."""
    require(type(data) is bytes and data.endswith(b'\n') and library_id
            and receipt.get('library_file_id') == library_id, 'destination')
    key = turn_key(receipt)
    require(type(key[1]) is int and receipt.get('version') == version
            and type(version) is int and version >= 0 and _capture(receipt), 'snapshot')
    targets = []
    for raw in data.splitlines():
        row = json.loads(raw)
        require(type(row) is dict, 'row')
        n = row.get('ledger_seq', row.get('seq'))
        if n == key[1] or (row.get('conversation_id'),row.get('turn_id')) == (key[0],key[2]):
            require(turn_key(row) == key, 'ambiguous turn')
            targets.append(row)
    require(len(targets) == 1 and receipt.get('sha256') == sha(data)
            and type(receipt.get('bytes')) is int and receipt['bytes'] == len(data), 'unbound receipt')
    src = targets[0]
    require(json.loads(data.splitlines()[-1]) == src, 'original snapshot required')
    require(src.get('input_origin') not in ('VOICE','VOICE_TRANSCRIPT'), 'voice turn')
    return key,src


def ready(data, receipt, library_id, version, candidate):
    """Gate acknowledged text candidates only. Never borrow another turn's header."""
    key,src = anchor(data,receipt,library_id,version)
    # inspect_sync accepts versions strictly before its exclusive upper bound.
    sync,resolved = inspect_sync(src,receipt,data,version+1,data)
    require(sync in ('VERIFIED','ACK_ONLY'), 'acknowledgement not established')
    detail = {}
    complete,start,mono = _clocks(receipt,detail)
    order,reason = _order(receipt,detail,resolved,complete,start,mono,True)
    require(order == 'PASS',reason)
    head = receipt.get('header')
    require(type(head) is str and head.startswith(start.strftime('**%Y-%m-%d %H:%M:%S JST**｜'))
            and '\n' not in head and '\r' not in head, 'bad clock')
    require(status_claim(sync,head,key[1],prior=receipt.get('prior_local_unconfirmed'))=='MATCH','unverified or contradictory sync heading')
    require(type(candidate) is str and candidate.startswith(head+'\n\n')
            and candidate[len(head)+2:].strip()
            and not candidate[len(head):].lstrip().startswith(head.split('｜')[0]), 'missing or repeated header')
    inspect_prose(candidate[len(head):],sync)
    return dict(turn=key,sha256=sha(candidate.encode()),sync=sync,final_observed=False)


def archive(db,data,receipt,library_id,version,final):
    """Authenticated observer calls this with an actual final. No synthetic turn.
    A bad header is retained as evidence. Only the first observation is stored.
    """
    key,src = anchor(data,receipt,library_id,version)
    target,issue = checked_target(final,{key},key[0])
    require(not issue and target == key and final['status']=='FULL','missing direct final')
    seen = stamp(final['captured_at_jst'])
    start = stamp(receipt.get('response_started_at_jst'))
    require(start and seen and start < seen,'capture time')
    first = final['assistant_verbatim'].splitlines()[0]
    identity = canonical([library_id,*key])
    payload = canonical(dict(receipt=receipt,final=final))
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS endpoints (k TEXT PRIMARY KEY,p TEXT NOT NULL,h TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO endpoints VALUES (?,?,?)',(identity,payload,sha(payload.encode())))
        old,digest = db.execute('SELECT p,h FROM endpoints WHERE k=?',(identity,)).fetchone()
        require(old == payload and sha(old.encode()) == digest,'conflicting archive')
    sync,_ = inspect_sync(src,receipt,data,version+1,data)
    return dict(sync_label=status_claim(sync,first,key[1],prior=receipt.get('prior_local_unconfirmed')),digest=digest,header_matches=first == receipt.get('header'),client_display='UNOBSERVED')


def recover(db,data,receipt,library_id,version):
    """Return a checked pair for the next authorized carrier. Do not write the ledger."""
    key,_ = anchor(data,receipt,library_id,version)
    # No final may have been committed yet. Never create a table on recovery,
    # infer the cause of its absence, or swallow errors from a damaged store.
    obj = db.execute("SELECT type FROM main.sqlite_master WHERE name='endpoints' "
                     "COLLATE NOCASE AND type IN ('table','view')").fetchone()
    require(obj is not None,'archive table absent')
    require(obj[0] == 'table','invalid archive schema')
    row = db.execute('SELECT p,h FROM main.endpoints WHERE k=?',(canonical([library_id,*key]),)).fetchone()
    require(row and sha(row[0].encode()) == row[1],'missing or corrupt')
    pair=json.loads(row[0])
    require(canonical(receipt)==canonical(pair['receipt']),'receipt changed')
    final=pair['final']
    require(checked_target(final,{key},key[0])==(key,None) and final['status']=='FULL','bad final')
    return dict(previous_preprocessing_receipt=receipt,previous_assistant_final=final)

# PEOS reference runtime. The host supplies permissions and durable storage.
