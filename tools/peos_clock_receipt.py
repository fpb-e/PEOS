"""Receipt for the current turn. The host supplies the confirmed final on a later turn."""
from datetime import datetime
from zoneinfo import ZoneInfo
from time import monotonic_ns

def wall():
    return datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="microseconds")

def resolve(result, row, identity):
    state = result.get('status')
    ok = state == 'SYNC_ACKNOWLEDGED'
    record = dict(conversation_id=row.get('conversation_id'),ledger_seq=row['seq'],
                  turn_id=row['turn_id'],user_turn_observed_at_jst=row['observed_at_jst'],
                  ledger_appended_at_jst=row['ledger_appended_at_jst'],append=True,
                  ack=ok,destination=identity,actual_client_display='UNOBSERVED')
    if ok:
        record.update(version=result['ack']['version'],ack_verified_at_jst=result['ack_time'],
                      readback_state='NOT_RUN')
    else:
        record.update(sync_state=result.get('sync_state','FAILED'),sync_resolved_at_jst=wall())
    result['preprocessing_receipt']=record

def finish(result,clock):
    receipt=result.get('preprocessing_receipt')
    completed=wall()
    end=monotonic_ns()
    start=monotonic_ns()
    try:
        supplied=clock()
    except Exception:
        supplied=None
    done=monotonic_ns()
    try:
        moment=datetime.fromisoformat(supplied)
        if moment.utcoffset().total_seconds()!=32400:
            raise ValueError
        shown=moment.strftime('%Y-%m-%d %H:%M:%S JST')
    except (AttributeError, TypeError, ValueError, OverflowError):
        supplied=shown=None
    result['response_started_at_jst']=supplied
    if receipt:
        receipt.update(preprocess_completed_at_jst=completed,preprocess_completed_monotonic_ns=end,
            response_clock_read_begin_monotonic_ns=start,response_clock_read_monotonic_ns=done,
            monotonic_source='time.monotonic_ns',monotonic_unit='ns',clock_scope='same process and same turn',
            clock_source='datetime.now(Asia/Tokyo)' if clock is wall else 'injected:'+getattr(clock,'__qualname__',type(clock).__name__),
            clock_status='OBSERVED' if supplied else 'FAILED',
            response_started_at_jst_iso=supplied,response_started_at_jst=shown)
    return shown

def bind_previous(row, prior, receipt):
    if receipt is None:return
    if not isinstance(receipt,dict) or 'previous_assistant_final' not in row:
        row['previous_receipt_status']='UNBOUND'
        return
    a=row['previous_assistant_final']
    key=(row.get('conversation_id'),a['in_reply_to_ledger_seq'],a['in_reply_to_turn_id'])
    if (receipt.get('conversation_id'),receipt.get('ledger_seq'),receipt.get('turn_id'))!=key:
        row['previous_receipt_status']='MISBOUND'
        return
    if not any((x.get('conversation_id'),x['seq'],x['turn_id'])==key for x in prior):
        row['previous_receipt_status']='MISBOUND'
        return
    row['previous_preprocessing_receipt']=receipt
    row['previous_receipt_status']='BOUND'

def compose(result,body):
    """Check the actual assembled string before returning it to the host."""
    if not isinstance(body,str):raise TypeError('visible body must be text')
    text=result.get('prefix','')
    text=(text+'\n\n' if text else '')+body
    stamp=result.get('response_started_at_jst')
    if stamp:
        expected=datetime.fromisoformat(stamp).strftime('**%Y-%m-%d %H:%M:%S JST**')
        if not text.startswith(expected):
            raise ValueError('first line differs from response clock')
    return text
