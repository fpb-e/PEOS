"""CM-002 saved-record review. Only evidence for the selected turn is considered.
Verdicts depend only on saved bytes and their version, never on test IDs.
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
    except ValueError:
        return None

def canonical(o):
    return json.dumps(o,ensure_ascii=False,sort_keys=True,separators=(',',':'))

def inspect_sync(row,r,prefix,version):
    """Return sync status and the last recorded event to wait for."""
    for k in ('user_turn_observed_at_jst','ledger_appended_at_jst'):
        if row.get(k)!=r.get(k):return 'BAD',None
    ob=stamp(r.get('user_turn_observed_at_jst'))
    ap=stamp(r.get('ledger_appended_at_jst'))
    if not ob or not ap or ob>ap or r.get('append') is not True:
        return 'BAD',None
    if r.get('ack') is False:
        outcome=r.get('sync_state')
        end=stamp(r.get('sync_resolved_at_jst'))
        if outcome not in ('FAILED','OFFLINE','CONFLICT','PAUSED') or not end or end<ap:
            return 'BAD',None
        if any(k in r for k in ('ack_verified_at_jst','readback_verified_at_jst','readback_sha256')):
            return 'BAD',None
        return outcome,end
    if r.get('ack') is not True or r.get('sync_state') in ('FAILED','OFFLINE','CONFLICT','PAUSED'):
        return 'BAD',None
    ack=stamp(r.get('ack_verified_at_jst'))
    ver=r.get('version')
    if not ack or ack<ap or type(ver) is not int or not 0<=ver<version:
        return 'BAD',None
    if r.get('readback_state') in ('FAILED','MISMATCH'):
        when=stamp(r.get('readback_resolved_at_jst'))
        if not when or when<ack:return 'BAD',None
        return 'READBACK_'+r['readback_state'],when
    if r.get('readback_state')=='NOT_RUN':
        if 'readback_sha256' in r or 'readback_verified_at_jst' in r:
            return 'BAD',None
        return 'ACK_ONLY',ack
    if not any(k in r for k in ('readback_verified_at_jst','readback_sha256','readback_state')):
        return 'ACK_ONLY',ack
    rb=stamp(r.get('readback_verified_at_jst'))
    if r.get('readback_state') not in (None,'VERIFIED') or not rb or rb<ack or sha(prefix)!=r.get('readback_sha256'):
        return 'BAD',None
    return 'VERIFIED',rb

def _check(data,seq,version,details):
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
        if isinstance(r,dict) and type(r.get('ledger_seq')) is int and (r.get('ledger_seq'),r.get('turn_id'),r.get('conversation_id',c))==(seq,t,c):
            receipts.setdefault(canonical(r),(j,r))
        supplements=row.get('assistant_final_supplements',[])
        if not isinstance(supplements,list):return 'HOLD','UNKNOWN','追補欄の形式不正'
        for a in [row.get('previous_assistant_final')]+supplements:
            if not isinstance(a,dict) or type(a.get('in_reply_to_ledger_seq')) is not int:continue
            if (a.get('conversation_id'),a.get('in_reply_to_ledger_seq'),a.get('in_reply_to_turn_id'))==(c,seq,t):
                replies.setdefault(canonical(a),(j,a))
    if len(receipts)!=1:
        return 'HOLD','UNKNOWN','同じ会話・元発言に対応する前処理記録が欠落または競合'
    j,r=next(iter(receipts.values()))
    if r.get('status')=='PARTIAL':
        return 'HOLD','UNKNOWN','前処理記録が部分的で時計順序を検証できない'
    sync,resolved=inspect_sync(src,r,b''.join(lines[:i+1]),version)
    details.update(receipt_row=rows[j].get('ledger_seq'),sync_resolved_at_jst=resolved.isoformat() if resolved else None,
                   preprocess_completed_at_jst=r.get('preprocess_completed_at_jst'),
                   response_started_at_jst=r.get('response_started_at_jst_iso'))
    if resolved is None:
        return 'HOLD',sync,'保存記録の型・順序・版・ハッシュの不整合'
    if len(replies)!=1:
        return 'HOLD',sync,'確定応答の参照先が不一致、欠落または競合'
    k,a=next(iter(replies.values()))
    if k!=j:return 'HOLD',sync,'前処理と応答の追補先が不一致'
    body=a.get('assistant_verbatim')
    if a.get('channel','final')!='final' or a.get('status')!='FULL' or a.get('source')!='VISIBLE_CONVERSATION_FINAL':
        return 'HOLD',sync,'確定した最終応答と確認できない'
    if not isinstance(body,str) or not body.strip() or sha(body.encode())!=a.get('sha256_utf8'):
        return 'HOLD',sync,'本文欠落またはハッシュ不一致'
    completed=stamp(r.get('preprocess_completed_at_jst'))
    started=stamp(r.get('response_started_at_jst_iso'))
    if not completed or not started or not isinstance(r.get('clock_source'),str) or not r['clock_source'].strip() or r.get('clock_status')=='FAILED':
        return 'HOLD',sync,'実測値・時計取得元・終了記録の不足'
    captured=stamp(a.get('captured_at_jst'))
    appended=stamp(rows[k].get('ledger_appended_at_jst'))
    if not captured or not appended or not started<captured<=appended:
        return 'HOLD',sync,'応答取得時刻が成立しない'
    expected=started.astimezone(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m-%d %H:%M:%S JST')
    details['expected_header']='**'+expected+'**'
    details['header']='PASS' if body.startswith(details['expected_header']) else 'FAIL'
    if r.get('response_time_source')=='INGRESS_COPY':
        details['order']='FAIL'
        return 'FAIL',sync,'受領時刻を転記'
    if started<resolved or started<completed:
        details['order']='FAIL'
        return 'FAIL',sync,'前処理または同期結果の確定前に取得'
    if completed<resolved:
        return 'HOLD',sync,'前処理終了と同期結果の順序が矛盾'
    if r.get('clock_scope')!='same process and same turn' or not isinstance(r.get('monotonic_source'),str) or not r['monotonic_source'].strip() or r.get('monotonic_unit')!='ns':
        return 'HOLD',sync,'比較可能な時計系を確認できない'
    e=r.get('preprocess_completed_monotonic_ns')
    b=r.get('response_clock_read_begin_monotonic_ns')
    aend=r.get('response_clock_read_monotonic_ns')
    if not all(type(n) is int and n>=0 for n in (e,b,aend)) or b>aend:
        return 'HOLD',sync,'読み取り順の証拠が不足'
    if aend<e:
        details['order']='FAIL'
        return 'FAIL',sync,'単調時計で終了より前の読み取りを確認'
    if b<=e:return 'HOLD',sync,'取得区間と終了境界が重複'
    expected=started.astimezone(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m-%d %H:%M:%S JST')
    details['order']='PASS'
    if not body.startswith('**'+expected+'**'):
        return 'FAIL',sync,'文頭の年月日・時分秒・JSTと実測値が不一致'
    if r.get('response_started_at_jst')!=expected:
        return 'HOLD',sync,'保存した時刻どうしが矛盾'
    return 'PASS',sync,'取得順と文頭が一致'


def audit(data,seq,version):
    details=dict(ledger_seq=seq,order='HOLD',header='HOLD')
    try:
        if type(seq) is not int or type(version) is not int or not isinstance(data,bytes):
            raise ValueError('typed inputs required')
        verdict,sync,why=_check(data,seq,version,details)
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        verdict,sync,why='HOLD','UNKNOWN','証跡の形式を確認できない'
    if verdict=='EXEMPT':details.update(order='EXEMPT',header='EXEMPT')
    if details['header']=='FAIL' and verdict=='HOLD':
        verdict,why='FAIL','確定文の先頭が取得値と不一致。'+why
    return dict(details,verdict=verdict,sync=sync,reason=why)

def check(data,seq,version):
    d=audit(data,seq,version)
    return d['verdict'],d['sync'],d['reason']

if __name__=='__main__':
    import argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description='Review exact ledger bytes, including original line endings.')
    p.add_argument('ledger',type=Path)
    p.add_argument('version',type=int)
    p.add_argument('numbers',nargs='+',type=int)
    args=p.parse_args()
    raw=args.ledger.read_bytes()
    for number in args.numbers:
        print(json.dumps(audit(raw,number,args.version),ensure_ascii=False))
