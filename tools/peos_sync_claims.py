"""CM-002-C. Compare generated labels with this turn's checked receipt.
Do not infer writes from a heading. No automatic repair, network or history access.
"""
import re
import unicodedata

ACK = {'同期済','同期済み','台帳同期済','台帳同期済み','保存応答あり','同期応答あり・再取得未実施',
       '同期済・再取得未実施','台帳同期済（ACK・再取得未確認）'}
CHECKED = {'同期・再取得照合済み','同期・再取得照合済','同期・照合済み','同期照合済み',
           '台帳同期済・再取得照合済','台帳同期済み・再取得照合済み','追記・同期済み、再取得SHA-256一致'}
UNTRIED = {'台帳同期未実施','同期未実施','台帳未同期','台帳の同期は未実施'}
STAMP = re.compile(r'^\*\*\d{4}-\d\d-\d\d \d\d:\d\d:\d\d JST\*\*｜')
PREFIX = re.compile(r'^(?:[^\s｜]{1,12}側の|文字入力・)?台帳([0-9]+)[ 　]+')

def _denies_checked(sync, label):
    return sync == 'VERIFIED' and label in ACK and ('未実施' in label or '未確認' in label)

def status_claim(sync,header,seq,*,prior=None):
    """sync comes from a verified receipt classifier, never from user text."""
    if not isinstance(header,str) or not STAMP.match(header):return 'UNVERIFIED'
    label=STAMP.sub('',header,count=1)
    gap=re.fullmatch(r'今回分は(.+?)（過去のローカル記録([1-9][0-9]*)件は同期未確認）',label)
    if gap:
        if type(prior) is not int or prior<=0:return 'UNVERIFIED'
        if str(prior)!=gap[2]:return 'CONFLICT'
        label=gap[1]
    elif prior is not None:return 'CONFLICT'
    match=PREFIX.match(label)
    if match:
        if match[1]!=str(seq):return 'CONFLICT'
        label=label[match.end():]
    if sync not in ('VERIFIED','ACK_ONLY'):return 'UNVERIFIED'
    if label in UNTRIED:return 'CONFLICT'
    if label in CHECKED:return 'MATCH' if sync=='VERIFIED' else 'CONFLICT'
    if label in ACK:
        if _denies_checked(sync, label):return 'CONFLICT'
        return 'MATCH'
    return 'UNVERIFIED'

# Only explicit operational assertions on separate lines in host-generated prose.
# An acknowledgement covers its own record. It says nothing about a past gap.
HISTORY=re.compile(r'(?:直前の|過去の|前の)?未同期(?:分(?:の)?)?[0-9一二三四五六七八九十百]+(?:往復|件|ターン)(?:分)?(?:も|を|は)?(?:補記|追記|復旧|同期)(?:済み?|完了|しました|した)')
def inspect_prose(text,sync):
    fence=None
    for raw in text.splitlines():
        line=raw.strip()
        m=re.match(r'^`{3,}|^~{3,}',line)
        if fence:
            if line==fence:fence=None
            continue
        if m:
            fence=m[0]
            continue
        if line.startswith(('>','「','『','`','“')):continue
        line=re.sub(r'^(?:・|[-*•+]\s+|[0-9]+[.)]\s+)','',line)
        label=STAMP.sub('',line).replace('**','').rstrip('。')
        if HISTORY.fullmatch(re.sub(r'\s','',unicodedata.normalize('NFKC',label))):
            raise ValueError('independent confirmation of prior records required')
        if label in UNTRIED and sync not in ('NO_LOCAL','DISCONNECTED','PAUSED','EXEMPT','CORE',
                                               'UNAVAILABLE','DENIED','UPDATE_DENIED','UPDATE_UNAVAILABLE',
                                               'WRONG_TARGET','READ_FAILED'):
            raise ValueError('no evidence that the write was skipped')
        if label in CHECKED and sync!='VERIFIED':
            raise ValueError('readback not confirmed')
        if _denies_checked(sync, label):
            raise ValueError('the receipt already confirms readback')
        if label in ACK and sync not in ('VERIFIED','ACK_ONLY','SYNC_ACKNOWLEDGED'):
            raise ValueError('current write not acknowledged')

# PEOS reference runtime. The host supplies permissions and durable storage.
