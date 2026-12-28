"""Final transport boundary. No clock, model, network or persistence calls.

Only the trusted host supplies a checked body and a turn receipt. A transport
can alter the separate header field. It cannot redefine the body boundary.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re

from peos_clock_receipt import compose
from peos_scoped_ledger import digest


class DeliveryHold(ValueError):
    """Keep evidence but emit no bytes for an ambiguous or mismatched frame."""


def check(condition, reason):
    if not condition:
        raise DeliveryHold(reason)


@dataclass(frozen=True)
class Frame:
    key: tuple
    header: str
    body: str

    @property
    def text(self):
        return self.header + self.body


@dataclass(frozen=True)
class Accepted:
    frame: Frame
    sha256: str
    body_sha256: str
    clock_available: bool


def sync_label(r):
    """Display the outcome of this turn. Readback is independent of the write."""
    sync = r['sync']
    d = r.get('diagnostic') or {}
    if sync == 'ACK_ONLY':
        return {'NOT_RUN': '同期応答あり・再取得未実施',
                'FAILED': '同期応答あり・再取得失敗'}.get(r.get('readback'), '同期応答あり・照合未確認')
    if sync == 'CONFLICT':
        return {True: 'ローカル記録・更新時に競合',
                False: 'ローカル記録・更新前に競合'}.get(d.get('write_attempted'), 'ローカル記録・競合')
    if sync == 'READ_FAILED':
        reason = {'STALE': '古い版のため更新保留', 'WRONG_TARGET': '保存先不一致',
                  'INVALID_FORMAT': '台帳形式不一致', 'INVALID_VERSION': '版番号を確認できず',
                  'CHANGED_FILE': '同じ版の内容が変化', 'REWRITTEN_PREFIX': '既存記録が変化'}
        return 'ローカル記録・' + reason.get(d.get('read_failure'), '読取失敗')
    return {'VERIFIED': '同期・照合済み', 'MISMATCH': '同期応答あり・再取得不一致',
            'ALREADY_PRESENT': '既存記録を確認', 'CORE': '基本設定', 'PAUSED': '前処理停止',
            'EXEMPT': '今回免除', 'UNAVAILABLE': ('ローカル記録・読取不可' if r['local']
                                            else '記録未実施・前処理利用不可'),
            'NO_LOCAL': '記録未実施・ローカル保存不可', 'DISCONNECTED': 'ローカル記録・未接続',
            'DENIED': 'ローカル記録・読取権限なし', 'WRONG_TARGET': 'ローカル記録・保存先不一致',
            'UPDATE_DENIED': 'ローカル記録・更新権限なし', 'UPDATE_UNAVAILABLE': 'ローカル記録・更新不可',
            'ACK_MISSING': 'ローカル記録・保存応答なし', 'ACK_INVALID': 'ローカル記録・保存応答不正',
            'UNKNOWN': 'ローカル記録・更新結果不明'}.get(sync)


def first_line(receipt, limited):
    """Validate the adopted attempt. Never substitute an input or display clock."""
    r = receipt
    order = [r.get(k) for k in ('preprocess_completed_monotonic_ns',
             'response_clock_read_begin_monotonic_ns', 'response_clock_read_monotonic_ns')]
    check(all(type(v) is int and v >= 0 for v in order)
          and order[0] < order[1] <= order[2]
          and r.get('clock_scope') == 'same process and same turn'
          and r.get('monotonic_source') == 'time.monotonic_ns'
          and r.get('monotonic_unit') == 'ns', 'CLOCK_ORDER')
    raw = r.get('response_started_at_jst_iso')
    if r.get('clock_status') == 'FAILED':
        check(raw is None and r.get('response_started_at_jst') is None, 'CLOCK_CONFLICT')
        stamp = '時刻取得不能'
    else:
        check(r.get('clock_status') == 'OBSERVED' and type(raw) is str, 'CLOCK_UNKNOWN')
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise DeliveryHold('CLOCK_FORMAT') from exc
        stamp = moment.strftime('%Y-%m-%d %H:%M:%S JST')
        check(moment.utcoffset() == timedelta(hours=9)
              and stamp == r.get('response_started_at_jst'), 'CLOCK_MISMATCH')
    sync = r.get('sync')
    check(type(sync) is str and sync and type(r.get('local')) is bool
          and type(r.get('ack')) is bool, 'STATUS_UNKNOWN')
    if sync in ('VERIFIED', 'ACK_ONLY', 'MISMATCH'):
        check(r['local'] and r['ack'], 'ACK_MISSING')
        check(type(r.get('version')) is int and r['version'] > 0, 'ACK_VERSION')
        if sync == 'ACK_ONLY':
            check(r.get('readback') in ('NOT_RUN', 'FAILED')
                  and r['readback'] == r.get('readback_state'), 'ACK_READBACK')
        if sync == 'MISMATCH':
            check(r.get('readback') == r.get('readback_state') == 'MISMATCH', 'ACK_READBACK')
    if sync in ('VERIFIED', 'ALREADY_PRESENT'):
        pin = r.get('verified')
        check(r['local'] and type(pin) is dict and type(pin.get('digest')) is str
              and re.fullmatch('[0-9a-f]{64}', pin['digest']), 'PIN_MISSING')
        if sync == 'VERIFIED':
            check(r.get('readback') == 'MATCH' and r.get('readback_state') == 'VERIFIED'
                  and r.get('readback_sha256') == pin['digest']
                  and type(pin.get('version')) is int and pin.get('version') == r.get('version')
                  and pin.get('file_id') == r.get('file_id'), 'FALSE_SUCCESS')
    status = sync_label(r)
    if r.get('sync_state')=='RECONCILED':
        pin=r.get('verified') or r.get('reconciled')
        check(r['local'] and not r['ack'] and type(pin) is dict
              and type(pin.get('digest')) is str and re.fullmatch('[0-9a-f]{64}',pin['digest'])
              and type(pin.get('version')) is int
              and (pin['version']>0 or (pin['version']==0
                   and (r.get('diagnostic') or {}).get('zero_based_versions') is True))
              and type(pin.get('size')) is int and pin['size']>0
              and type(pin.get('file_id')) is str and pin['file_id']
              and r.get('reconciliation_sha256')==pin.get('digest')
              and type(r.get('reconciliation_version')) is int
              and r.get('reconciliation_version')==pin.get('version')
              and r.get('reconciliation_bytes')==pin.get('size'),'INVALID_RECONCILIATION')
        status='既存記録を確認・保存応答なし'
    status = status or ('ローカル記録・同期未確認' if r['local'] else '記録未実施')
    if 'prior_local_unconfirmed' in r:
        prior = r['prior_local_unconfirmed']
        check(type(prior) is int and prior > 0 and r['local']
              and (sync in ('VERIFIED', 'ACK_ONLY') or r.get('sync_state') == 'RECONCILED'),
              'INVALID_PRIOR_COUNT')
        status = f'今回分は{status}（過去のローカル記録{prior}件は同期未確認）'
    return '**' + stamp + '**｜' + status + ('・三観点未確認' if limited else '')


def freeze(owner, conversation, turn, version, receipt, body, *, limited=False):
    check(all(type(x) is str and x for x in (owner, conversation, turn))
          and type(version) is int and version >= 0, 'SCOPE')
    check(type(receipt) is dict and receipt.get('conversation_id') == conversation
          and receipt.get('turn_id') == turn, 'TURN')
    seq = receipt.get('ledger_seq')
    check(receipt.get('append') is receipt.get('local')
          and ((type(seq) is int and seq > 0) if receipt.get('local') else seq is None), 'LEDGER')
    check(type(body) is str and body.strip(), 'BODY_MISSING')
    header = first_line(receipt, limited)
    full = compose(dict(prefix=header, response_started_at_jst=receipt['response_started_at_jst_iso']), body)
    key = (owner, conversation, turn, version, seq, digest(receipt))
    frame = Frame(key, header + '\n\n', body)
    check(full == frame.text, 'ASSEMBLY')
    return Accepted(frame, digest(full.encode()), digest(body.encode()), receipt['clock_status']=='OBSERVED')


def recoverable(header, original):
    if not header or header == original + original:
        return True
    if re.fullmatch(r'\*\*\d{4}年\d\d月\d\d日 \d\d:\d\d\*\*\n\n',header):
        return True
    mark, bar, tail = header.partition('｜')
    if not bar or tail != original.partition('｜')[2]:
        return False
    return bool(re.fullmatch(r'\*\*\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?(?: JST)?\*\*',mark))


def prepare_send(accepted, outgoing):
    """Check the actual last frame, before any byte is handed to the caller."""
    expected = accepted.frame
    check(type(outgoing) is Frame and type(outgoing.header) is str
          and type(outgoing.body) is str, 'UNKNOWN_BOUNDARY')
    check(type(outgoing.key) is tuple and digest(outgoing.key) == digest(expected.key), 'WRONG_TURN')
    check(outgoing.body.encode() == expected.body.encode()
          and digest(outgoing.body.encode()) == accepted.body_sha256, 'BODY_CHANGED')
    action = 'UNCHANGED'
    if outgoing.header != expected.header:
        check(recoverable(outgoing.header, expected.header), 'HEADER_OR_STATUS_CONFLICT')
        outgoing = expected
        action = 'REPAIRED'
    check(outgoing.text == expected.text and digest(outgoing.text.encode()) == accepted.sha256,
          'FULL_DIGEST')
    return outgoing.text, action if accepted.clock_available else 'CLOCK_UNAVAILABLE'

# Part of the scoped PEOS host interface.

# PEOS reference runtime. The host supplies permissions and durable storage.
