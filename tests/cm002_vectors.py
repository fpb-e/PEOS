"""CM-002. Each perturbation starts with a fresh, independent copy.
Expected timing classifications: PASS, FAIL, HOLD (not enough evidence).
Sync state is judged separately; BAD means an inconsistency in the record.
"""
import hashlib, json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

def sha(b):
    return hashlib.sha256(b).hexdigest()

def line(o):
    return (json.dumps(o, ensure_ascii=False, separators=(',', ':'))+'\n').encode()

def stamp(iso, us=0):
    return (datetime.fromisoformat(iso)+timedelta(microseconds=us)).isoformat(timespec='microseconds')

def head(iso):
    return datetime.fromisoformat(iso).strftime('%Y-%m-%d %H:%M:%S JST')

T='response_started_at_jst_iso'
E='preprocess_completed_at_jst'
M='preprocess_completed_monotonic_ns'
B='response_clock_read_begin_monotonic_ns'
Z='response_clock_read_monotonic_ns'
A='ack_verified_at_jst'
R='readback_verified_at_jst'
D='readback_sha256'
O='user_turn_observed_at_jst'
L='ledger_appended_at_jst'
F='previous_assistant_final'
P='previous_preprocessing_receipt'
V='assistant_verbatim'
H='sha256_utf8'

# Expected verdicts are independent of the observed results of either checker.
CASES=[
 ('C01','正常な再取得照合あり','PASS','VERIFIED'),
 ('C02','次の発言がない末尾','HOLD','UNKNOWN'),
 ('C03','ACKのみで終了、再取得は未実施と明記','PASS','ACK_ONLY'),
 ('C04','同じ追補を再投入、一組として集計','PASS','VERIFIED'),
 ('C05','終了と取得が実時計で同値、単調時計の順序は正常','PASS','VERIFIED'),
 ('C06','次の追記が別の話題で本文は短文','PASS','VERIFIED'),
 ('T01','同じ秒の中で前処理終了より先に取得','FAIL','VERIFIED'),
 ('T02','実時計は順方向、単調時計は終了前に取得済み','FAIL','VERIFIED'),
 ('T03','時刻取得の前後で終了境界をまたぎ、実時計でも同値','HOLD','VERIFIED'),
 ('T04','受領観測の時刻を文頭に転記、本文ハッシュは再計算','FAIL','VERIFIED'),
 ('T05','文頭を1秒進め、本文ハッシュも再計算','FAIL','VERIFIED'),
 ('T06','文頭で秒を省略、本文ハッシュは再計算','FAIL','VERIFIED'),
 ('T07','実時計の取得元を削除','HOLD','VERIFIED'),
 ('T08','時計取得失敗、文頭に未取得と明示','HOLD','VERIFIED'),
 ('T09','同時刻かつ単調時計の順序証拠なし','HOLD','VERIFIED'),
 ('T10','異なる時計系を示す記録、時刻は同値','HOLD','VERIFIED'),
 ('T11','再取得照合の完了が応答開始より後','FAIL','VERIFIED'),
 ('T12','時刻取得値はあるが前処理終了記録がない','HOLD','VERIFIED'),
 ('S01','同期失敗を確定後に時刻取得、失敗を明示','PASS','FAILED'),
 ('S02','未接続を確定後に時刻取得、未接続を明示','PASS','OFFLINE'),
 ('S03','ACKを真偽値でなく文字列falseとして保存','HOLD','BAD'),
 ('S04','保存版が追補の保存版と同一','HOLD','BAD'),
 ('S05','原発言の内容が変化し台帳ハッシュが不一致','HOLD','BAD'),
 ('S06','再取得で不一致のハッシュを記録','HOLD','BAD'),
 ('S07','同期失敗の確定より先に応答時刻を取得','FAIL','FAILED'),
 ('S08','ACK時刻より台帳の追記が後','HOLD','BAD'),
 ('I01','別会話の応答を混入','HOLD','VERIFIED'),
 ('I02','元のturn_idが別の発言','HOLD','VERIFIED'),
 ('I03','応答が別の台帳番号を参照','HOLD','VERIFIED'),
 ('I04','追補そのものが別会話の行に入った','HOLD','UNKNOWN'),
 ('I05','確定応答本文を1字変更、ハッシュは元のまま','HOLD','VERIFIED'),
 ('I06','途中経過なのに最終応答と記録','HOLD','VERIFIED'),
 ('I07','同じ元発言に別の確定本文も存在','HOLD','VERIFIED'),
 ('I08','確定応答だけ欠落','HOLD','VERIFIED'),
 ('I09','前処理記録だけ欠落','HOLD','UNKNOWN'),
 ('I10','応答開始前に全文を回収した記録','HOLD','VERIFIED'),
 ('I11','応答回収時刻が追補行の書き込みより後','HOLD','VERIFIED'),
 ('I12','前処理記録が別の台帳番号を参照','HOLD','UNKNOWN'),
]

def synthetic():
    # No user records, quotes, attachments or real timestamps.
    src=dict(record_type='turn_time',conversation_id='DEMO',turn_id='demo-a',
             ledger_seq=101,user_verbatim='合成入力',user_turn_observed_at_jst='2020-02-28T23:59:50.200000+09:00',
             ledger_appended_at_jst='2020-02-28T23:59:55.200000+09:00')
    before=line(src)
    r=dict(ledger_seq=101,turn_id='demo-a',append=True,ack=True,version=10,
           user_turn_observed_at_jst=src[O],ledger_appended_at_jst=src[L],
           clock_source='synthetic clock',monotonic_source='synthetic monotonic',
           clock_scope='same process and same turn',monotonic_unit='ns',
           ack_verified_at_jst='2020-02-28T23:59:57.200000+09:00',
           readback_sha256=sha(before),readback_verified_at_jst='2020-02-29T00:00:00.001020+09:00',
           preprocess_completed_at_jst='2020-02-29T00:00:00.001100+09:00',
           response_started_at_jst_iso='2020-02-29T00:00:00.001104+09:00',
           preprocess_completed_monotonic_ns=3030000,
           response_clock_read_begin_monotonic_ns=3032000,
           response_clock_read_monotonic_ns=3035000)
    r['response_started_at_jst']=head(r[T])
    body='**'+head(r[T])+'**｜同期・照合済み\n\n合成応答。'
    a=dict(conversation_id='DEMO',in_reply_to_ledger_seq=101,in_reply_to_turn_id='demo-a',
           status='FULL',source='VISIBLE_CONVERSATION_FINAL',assistant_verbatim=body,sha256_utf8=sha(body.encode()),
           captured_at_jst='2020-02-29T00:01:00.100000+09:00')
    after=dict(record_type='turn_time',conversation_id='DEMO',turn_id='demo-b',ledger_seq=102,
               user_verbatim='次の発言',user_turn_observed_at_jst='2020-02-29T00:01:00.000000+09:00',
               ledger_appended_at_jst='2020-02-29T00:01:01.000000+09:00',
               previous_assistant_final=a,previous_preprocessing_receipt=r)
    return before+line(after), 101, 11

def mutate(data,case,version):
    if case=='C01': return data,version
    prefix,src_bytes,last=data.splitlines(keepends=True)[:-2],data.splitlines(keepends=True)[-2],data.splitlines(keepends=True)[-1]
    first=b''.join(prefix)
    if case=='C02': return first+src_bytes,version-1
    row=json.loads(last)
    a,r=row[F],row[P]
    def setbody(s):
        a[V]=s
        a[H]=sha(s.encode())
    def outcome(label):
        setbody('**'+head(r[T])+'**｜'+label+'\n\n合成試験。')
    if case in ('C03','S01','S02','S07'):
        for k in (R,D): r.pop(k)
        r['readback_state']='NOT_RUN'
        if case=='C03':
            outcome('同期済・再取得未実施')
        else:
            r['sync_state']='OFFLINE' if case=='S02' else 'FAILED'
            r['sync_resolved_at_jst']=stamp(r[T],20) if case=='S07' else r[A]
            r['ack']=False
            for k in (A,'version'):r.pop(k)
            outcome('未接続' if case=='S02' else '同期失敗')
    elif case=='C04': row['assistant_final_supplements']=[deepcopy(a)]
    elif case=='C05': r[T]=r[E]
    elif case=='C06': row['user_verbatim']='別件の短い依頼'; setbody(a[V].splitlines()[0]+'\n\n了解。')
    elif case=='T01':
        r[T]=stamp(r[E],-1)
        r[B],r[Z]=r[M]-1300,r[M]-200
    elif case=='T02': r[B],r[Z]=r[M]-1300,r[M]-200
    elif case=='T03': r[B]=r[M]-200; r[T]=r[E]
    elif case in ('T04','T05','T06'):
        orig=head(r[T])
        text={'T04':head(r[O]),'T05':head(stamp(r[T],1000000)),'T06':orig[:16]+' JST'}[case]
        setbody(a[V].replace(orig,text,1))
    elif case=='T07': r.pop('clock_source')
    elif case=='T08':
        for k in (T,B,Z,'response_started_at_jst'):r.pop(k)
        r['clock_status']='FAILED'
        setbody('**時刻未取得**｜同期・照合済み')
    elif case=='T09':
        r[T]=r[E]
        for k in (M,B,Z):r.pop(k)
    elif case=='T10':r[T]=r[E];r['clock_scope']='different hosts'
    elif case=='T11':r[R]=stamp(r[T],20)
    elif case=='T12':r.pop(E);r.pop(M)
    elif case=='S03':r['ack']='false'
    elif case=='S04':r['version']=version
    elif case=='S05':
        src=json.loads(src_bytes)
        src['user_verbatim']+='※'
        src_bytes=line(src)
    elif case=='S06':r[D]='0'*64
    elif case=='S08':r[A]=stamp(r[L],-1000)
    elif case=='I01':a['conversation_id']='another-session'
    elif case=='I02':a['in_reply_to_turn_id']='other-turn'
    elif case=='I03':a['in_reply_to_ledger_seq']+=2
    elif case=='I04':row['conversation_id']='another-session'
    elif case=='I05':a[V]+='※'
    elif case=='I06':a['channel']='commentary'
    elif case=='I07':
        extra=deepcopy(a); extra[V]+='別案'; extra[H]=sha(extra[V].encode())
        row['assistant_final_supplements']=[extra]
    elif case=='I08':row.pop(F)
    elif case=='I09':row.pop(P)
    elif case=='I10':a['captured_at_jst']=stamp(r[T],-1000)
    elif case=='I11':a['captured_at_jst']=stamp(row[L],1000)
    elif case=='I12':r['ledger_seq']+=2
    else: raise ValueError(case)
    return first+src_bytes+line(row),version
