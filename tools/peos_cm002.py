"""CM-002: audit final bytes, sync outcome and response-clock boundaries independently.
No expected labels, transcript text or turn numbers are used for classification.
"""
import json, hashlib, re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

def sha(b):
    return hashlib.sha256(b).hexdigest()

def stamp(s):
    if not isinstance(s,str):
        return None
    try:
        v=datetime.fromisoformat(s)
        return v if v.utcoffset()==timedelta(hours=9) else None
    except (ValueError,OverflowError):
        return None

def canonical(o):
    return json.dumps(o,ensure_ascii=False,sort_keys=True,separators=(',',':'))

# Clock fields by format. Never assemble a clock interval from different formats.
_CLOCKS={
    'legacy': ('preprocess_completed_at_jst','preprocess_completed_monotonic_ns',
               'response_clock_read_begin_monotonic_ns','response_clock_read_monotonic_ns','monotonic_source'),
    'modern': ('preprocessing_completed_at_jst','preprocessing_completed_mono_ns',
               'response_clock_start_mono_ns','response_clock_end_mono_ns','monotonic_clock_source'),
    'capture': ('preprocess_completed_at_jst','preprocess_complete_monotonic_ns',
                'display_capture_begin_monotonic_ns','display_capture_end_monotonic_ns','monotonic_clock')
}

def _capture(r):
    return any(k in r for k in _CLOCKS['capture'][1:])

def _conflict(r,keys):
    values=[r[k] for k in keys if k in r]
    return any(type(v)!=type(values[0]) or v!=values[0] for v in values[1:])

def inspect_sync(row,r,prefix,version,ledger=None):
    """BAD means contradicted or malformed. UNKNOWN means missing evidence."""
    bad=('BAD',None)
    unknown=('UNKNOWN',None)
    for key in ('user_turn_observed_at_jst','ledger_appended_at_jst'):
        if key not in r or key not in row:return unknown
        if row[key]!=r[key]:return bad
    ob=stamp(r.get('user_turn_observed_at_jst'))
    ap=stamp(r.get('ledger_appended_at_jst'))
    if _conflict(r,('local_commit_at_jst','local_persisted_at_jst')):return bad
    commit=stamp(r.get('local_commit_at_jst',r.get('local_persisted_at_jst',r.get('ledger_appended_at_jst'))))
    if _capture(r):
        # The local append digest authenticates the prefix even without a readback.
        # Never count this local digest as verification by the remote store.
        if not all(k in r for k in ('local_persisted_at_jst','bytes','sha256')):return unknown
        if type(r['bytes']) is not int or r['bytes']!=len(prefix) or r['sha256']!=sha(prefix):return bad
        if 'prior_bytes' in r or 'prior_sha256' in r:
            if 'prior_bytes' not in r or 'prior_sha256' not in r:return unknown
            size=r['prior_bytes']
            if type(size) is not int or size!=prefix.rfind(b'\n',0,-1)+1 or r['prior_sha256']!=sha(prefix[:size]):return bad
    if 'append' not in r:return unknown
    if not ob or not ap or not commit or not ob<=ap<=commit or r['append'] is not True:return bad
    if r.get('ack') is None:return unknown
    state=r.get('sync_state')
    if r.get('ack') is False:
        if any(k in r for k in ('ack_verified_at_jst','readback_verified_at_jst','readback_sha256')):return bad
        end=stamp(r.get('sync_resolved_at_jst'))
        if not end or end<commit:return bad
        if state=='RECONCILED':
            checked=stamp(r.get('reconciliation_verified_at_jst'))
            size=r.get('reconciliation_bytes',len(prefix))
            source=ledger if ledger is not None else prefix
            if not checked or not r.get('reconciliation_sha256'):return unknown
            if not (commit<=checked<=end and type(size)is int and len(prefix)<=size<=len(source)):return bad
            if size!=len(prefix) and not source[:size].endswith(b'\n'):return bad
            if sha(source[:size])!=r['reconciliation_sha256']:return bad
            ver=r.get('reconciliation_version',r.get('version'))
            if type(ver) is not int or not 0<=ver<version:return bad
            return state,end
        if state not in ('FAILED','OFFLINE','CONFLICT','PAUSED'):return bad
        return state,end
    if r.get('ack') is not True or state in ('FAILED','OFFLINE','CONFLICT','PAUSED','RECONCILED'):return bad
    if 'ack_verified_at_jst' not in r or 'version' not in r:return unknown
    ack=stamp(r['ack_verified_at_jst'])
    ver=r['version']
    if not ack or ack<commit or type(ver) is not int or not 0<=ver<version:return bad
    if _capture(r) and 'expected_current_version' in r:
        expected=r['expected_current_version']
        if type(expected) is not int or expected<0 or ver!=expected+1:return bad
    rbstate=r.get('readback_state')
    if rbstate in ('FAILED','MISMATCH'):
        when=stamp(r.get('readback_resolved_at_jst'))
        if not when or when<ack:return bad
        return 'READBACK_'+rbstate,when
    if rbstate=='NOT_RUN':
        if 'readback_sha256' in r or 'readback_verified_at_jst' in r:return bad
        return 'ACK_ONLY',ack
    if not any(k in r for k in ('readback_verified_at_jst','readback_sha256','readback_state')):
        return 'ACK_ONLY',ack
    if rbstate not in (None,'VERIFIED'):return bad
    if 'readback_sha256' in r and sha(prefix)!=r['readback_sha256']:return bad
    if 'readback_verified_at_jst' not in r or 'readback_sha256' not in r:return unknown
    rb=stamp(r['readback_verified_at_jst'])
    if not rb or rb<ack:return bad
    return 'VERIFIED',rb

def _clocks(r,d):
    """The capture format records scope with two independent booleans."""
    modern=any(k in r for k in _CLOCKS['modern'])
    fmt='capture' if _capture(r) else 'modern' if modern else 'legacy'
    d['clock_format']=fmt
    conflict=any(_conflict(r,keys) for keys in zip(*_CLOCKS.values()))
    complete,e,b,end,source=(r.get(k) for k in _CLOCKS[fmt])
    scope=r.get('clock_scope')=='same process and same turn'
    if fmt=='capture':
        scope=(r.get('same_process') is True and r.get('same_turn') is True
               and ('clock_scope' not in r or scope))
    if fmt=='legacy':
        started=r.get('response_started_at_jst_iso')
    else:
        started=r.get('response_started_at_jst')
        if _conflict(r,('response_started_at_jst','response_started_at_jst_iso')):conflict=True
    d.update(preprocess_completed_at_jst=complete,response_started_at_jst=started,
             clock_scope_recorded=scope)
    if conflict:
        d['clock_fields_conflict']=True
        return None,None,None
    wall=stamp(started)
    if (not wall or not isinstance(r.get('clock_source'),str) or not r['clock_source'].strip()
        or r.get('clock_status')=='FAILED' or r.get('response_time_source')=='PRIOR_VISIBLE_FINAL'):
        wall=None
    return stamp(complete),wall,(e,b,end,source)

def _order(r,d,resolved,completed,started,mono,strict):
    if r.get('response_time_source')=='INGRESS_COPY':return 'FAIL','受領時刻の転記'
    if not started or not completed or not mono:return 'HOLD','時計元・実測値・終了記録の不足または競合'
    if started<completed or (resolved and started<resolved):return 'FAIL','前処理終了または同期結果の確定前に採時'
    e,b,end,source=mono
    modern=d['clock_format']=='modern'
    if not d['clock_scope_recorded']:
        if 'clock_scope' in r or strict or not modern:return 'HOLD','同一処理の時計系を確認できない'
        if not all(re.search(r'T\d\d:\d\d:\d\d\.\d{3,9}\+09:00$',x)
                   for x in (d['preprocess_completed_at_jst'],d['response_started_at_jst'])):
            return 'HOLD','同一処理の明示がなく高精度時刻も不足'
    if (not isinstance(source,str) or not source.strip() or
        (d['clock_format']!='legacy' and source!='time.monotonic_ns') or r.get('monotonic_unit','ns' if modern else None)!='ns'):
        return 'HOLD','単調時計系の記録不足'
    if not all(type(n)is int and n>=0 for n in (e,b,end)) or b>end:return 'HOLD','単調時計の区間不明'
    d['begin_delta_ns']=b-e
    if end<e:return 'FAIL','単調時計で終了前の読み取りを確認'
    if b<=e:return 'HOLD','取得区間と終了境界が重複'
    if not resolved or completed<resolved or r.get('status')=='PARTIAL':
        return 'HOLD','前処理の終了条件を裏付けられない'
    return 'PASS','時刻の取得順を確認'

_HEADER=re.compile(r'^\*\*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} JST)\*\*')
def _display(d,a,r,started,carrier):
    """A demonstrated omission on an authenticated final needs no receipt."""
    body=a.get('assistant_verbatim')
    if a.get('channel','final')!='final' or a.get('status')!='FULL' or a.get('source')!='VISIBLE_CONVERSATION_FINAL':
        return 'HOLD','直接の確定応答が不足'
    if not isinstance(body,str) or not body.strip() or sha(body.encode())!=a.get('sha256_utf8'):
        return 'HOLD','本文欠落またはハッシュ不一致'
    d['direct_final']=True
    capture=stamp(a.get('captured_at_jst'))
    append=stamp(carrier.get('ledger_appended_at_jst'))
    if (capture and append and capture>append) or (capture and started and capture<=started):
        return 'HOLD','全文回収時刻が矛盾'
    if r.get('clock_status')=='FAILED' and body.startswith(('**時刻未取得**','**時刻取得不能**')):
        d['header_shape']='CLOCK_UNAVAILABLE'
        return 'HOLD','時計取得の失敗を明示'
    head=_HEADER.match(body)
    if not head:
        d['header_shape']='ABSENT_OR_INCOMPLETE'
        return 'FAIL','確定原文に完全な文頭日時がない'
    try:datetime.strptime(head[1],'%Y-%m-%d %H:%M:%S JST')
    except ValueError:
        d['header_shape']='INVALID_DATE'
        return 'FAIL','文頭の日付・時刻が不正'
    d['header_shape']='COMPLETE'
    if not started:return 'HOLD','文頭はあるが独立した取得値が不足'
    shown=started.astimezone(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m-%d %H:%M:%S JST')
    d['expected_header']='**'+shown+'**'
    if head[1]!=shown:return 'FAIL','文頭と採時値が不一致'
    if not capture or not append:return 'HOLD','全文回収の証跡が不足'
    if d['clock_format']=='legacy' and r.get('response_started_at_jst')!=shown:return 'HOLD','保存した時刻が不足または矛盾'
    if d['clock_format']=='capture' and r.get('header')!=body.splitlines()[0]:
        return 'HOLD','確定原文と受領票の文頭記録が不一致または不足'
    return 'PASS','文頭一致'

def _check(data,seq,version,details,strict_scope):
    try:
        lines=data.splitlines(keepends=True)
        rows=[json.loads(t) for t in lines]
        for row in rows:
            if isinstance(row,dict):
                if 'seq' in row:row.setdefault('ledger_seq',row['seq'])
                if 'observed_at_jst' in row:row.setdefault('user_turn_observed_at_jst',row['observed_at_jst'])
    except (ValueError,TypeError):
        return 'HOLD','UNKNOWN','台帳の形式不正'
    if not all(isinstance(row,dict) for row in rows):
        return 'HOLD','UNKNOWN','台帳行の形式不正'
    positions=[i for i,x in enumerate(rows) if x.get('ledger_seq')==seq]
    if len(positions)!=1:
        return 'HOLD','UNKNOWN','元発言を一意に特定できない'
    i=positions[0]
    src=rows[i]
    if _conflict(src,('seq','ledger_seq')) or _conflict(src,('observed_at_jst','user_turn_observed_at_jst')):
        return 'HOLD','UNKNOWN','元発言の識別子または時刻が競合'
    c=src.get('conversation_id')
    t=src.get('turn_id')
    if type(src.get('ledger_seq')) is not int or not isinstance(c,str) or not c or not isinstance(t,str) or not t:
        return 'HOLD','UNKNOWN','元発言の識別子が不足'
    if src.get('review_exemption') in ('FIXED_BOOT','URGENT','EXPLICIT_PAUSE') and src.get('verified_exception_ref'):
        return 'EXEMPT','UNKNOWN','別途確認した免除記録あり'
    typed=src.get('typed_delta')
    if (isinstance(typed,dict) and typed.get('kind')=='BOOT_COMMAND'
            and typed.get('observed_response')=='FIXED_BOOT_LITERAL' and src.get('user_verbatim')=='PEOS起動'):
        return 'EXEMPT','UNKNOWN','起動命令と固定起動応答の記録あり'
    receipts={}
    replies={}
    for j,row in enumerate(rows[i+1:],i+1):
        if row.get('conversation_id')!=c:continue
        r=row.get('previous_preprocessing_receipt')
        if isinstance(r,dict) and type(r.get('ledger_seq')) is int and (r.get('ledger_seq'),r.get('turn_id'),r.get('conversation_id',None if _capture(r) else c))==(seq,t,c):
            receipts.setdefault(canonical(r),(j,r))
        supplements=row.get('assistant_final_supplements',[])
        if not isinstance(supplements,list):return 'HOLD','UNKNOWN','追補欄の形式不正'
        for a in [row.get('previous_assistant_final')]+supplements:
            if not isinstance(a,dict) or type(a.get('in_reply_to_ledger_seq')) is not int:continue
            if (a.get('conversation_id'),a.get('in_reply_to_ledger_seq'),a.get('in_reply_to_turn_id'))==(c,seq,t):
                replies.setdefault(canonical(a),(j,a))
    d=details
    sync='UNKNOWN'
    j=None
    started=None
    r={}
    order_reason='同じ発言の受領票が欠落または競合'
    if len(receipts)==1:
        j,r=next(iter(receipts.values()))
        sync,resolved=inspect_sync(src,r,b''.join(lines[:i+1]),version,data)
        d.update(receipt_row=rows[j].get('ledger_seq'),sync_resolved_at_jst=resolved.isoformat() if resolved else None)
        completed,started,mono=_clocks(r,d)
        d['order'],order_reason=_order(r,d,resolved,completed,started,mono,strict_scope)
    if len(replies)!=1:
        display_reason='確定応答の参照先が不一致、欠落または競合'
    else:
        k,a=next(iter(replies.values()))
        d['final_row']=rows[k].get('ledger_seq')
        terminal={'NO_FINAL_TURN_INTERRUPTED':'VISIBLE_CONVERSATION_TURN_ABORTED',
                  'NO_FINAL_USER_STEERING':'VISIBLE_CONVERSATION'}
        state=a.get('status')
        if (state in terminal and a.get('source')==terminal[state] and a.get('assistant_verbatim') in (None,'')
            and a.get('sha256_utf8') in (None,sha(b'')) and a.get('channel','final')=='final'):
            return 'EXEMPT',sync,state
        d['header'],display_reason=_display(d,a,r,started,rows[k])
        if j is not None and k!=j and d['header']=='PASS':
            d['header']='HOLD'
            display_reason='確定応答と受領票の追補先が異なる'
    if 'FAIL' in (d['order'],d['header']):verdict='FAIL'
    elif d['order']==d['header']=='PASS':verdict='PASS'
    else:verdict='HOLD'
    return verdict,sync,order_reason+'。'+display_reason

def audit(data,seq,version,*,strict_scope=False):
    details=dict(ledger_seq=seq,order='HOLD',header='HOLD',direct_final=False)
    try:
        if type(seq) is not int or type(version) is not int or not isinstance(data,bytes):
            raise ValueError('typed inputs required')
        verdict,sync,why=_check(data,seq,version,details,strict_scope)
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        verdict,sync,why='HOLD','UNKNOWN','証跡の形式を確認できない'
    if verdict=='EXEMPT':details.update(order='EXEMPT',header='EXEMPT')
    return dict(details,verdict=verdict,sync=sync,reason=why)

def check(data,seq,version,*,strict_scope=False):
    d=audit(data,seq,version,strict_scope=strict_scope)
    return d['verdict'],d['sync'],d['reason']

if __name__=='__main__':
    import argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description='Review exact ledger bytes, including original line endings.')
    p.add_argument('ledger',type=Path)
    p.add_argument('version',type=int)
    p.add_argument('numbers',nargs='+',type=int)
    p.add_argument('--strict-scope',action='store_true')
    args=p.parse_args()
    raw=args.ledger.read_bytes()
    for number in args.numbers:
        print(json.dumps(audit(raw,number,args.version,strict_scope=args.strict_scope),ensure_ascii=False))

# Part of the scoped PEOS host interface.

# PEOS reference runtime. The host supplies permissions and durable storage.
