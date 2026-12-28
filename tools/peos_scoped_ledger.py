"""One host-authorized ledger per principal. No discovery by filename.

The adapter is trusted host code. Its binding and access are obtained separately
from the prompt. Reads return an immutable Snapshot. A write returns an Ack.
A changed or unavailable destination never causes creation of another file.
"""
from dataclasses import asdict, dataclass
import json
from peos_clock_receipt import wall
from hashlib import sha256


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(value):
    return sha256(value if isinstance(value, bytes) else encode(value).encode()).hexdigest()


@dataclass(frozen=True)
class Binding:
    principal: str
    namespace: str
    local_id: str
    stable_id: str
    purpose: str = 'TURN_LEDGER'

    def __post_init__(self):
        if self.purpose != 'TURN_LEDGER' or not all(
                isinstance(x, str) and x.strip() for x in asdict(self).values()):
            raise ValueError('verified ledger binding required')


@dataclass(frozen=True)
class Snapshot:
    binding: Binding
    version: int
    file_id: str
    data: bytes


@dataclass(frozen=True)
class Ack:
    binding: Binding
    version: int
    file_id: str
    success: bool


class Conflict(Exception):
    """A compare-and-swap failed."""


class SnapshotError(ValueError):
    """Only fixed, non-identifying reason codes are copied to a receipt."""
    def __init__(self, reason, message='snapshot'):
        super().__init__(message)
        self.reason = reason


def valid_version(adapter, version):
    """Zero is opt-in host metadata. Neither the user text nor the row can enable it."""
    return type(version) is int and (version > 0 or
            (version == 0 and getattr(adapter, 'zero_based_versions', False) is True))


def diagnose(binding, adapter, grants, mode, paused, exempt, clock):
    matched = adapter is not None and adapter.binding == binding
    def access(kind):
        if kind not in grants:
            return 'DENIED'
        if adapter is None:
            return 'DISCONNECTED'
        if not matched:
            return 'WRONG_TARGET'
        return 'AVAILABLE' if kind in adapter.capabilities else 'UNAVAILABLE'
    return dict(mode=mode, paused=paused, exempt=exempt, clock=callable(clock),
                processor='processor' in grants, local='AVAILABLE' if 'local' in grants else 'DENIED',
                read=access('read'), update=access('update'), readback=access('readback'),
                write_attempted=False, readback_attempted=False, actual_read='NOT_RUN')


def lines(data):
    if type(data) is not bytes or (data and not data.endswith(b'\n')):
        raise ValueError('incomplete ledger')
    records = [json.loads(line) for line in data.splitlines()]
    keys = set()
    for i, row in enumerate(records, 1):
        key = row['conversation_id'], row['turn_id']
        if (key in keys or not all(isinstance(x, str) and x for x in key)
                or type(row['ledger_seq']) is not int or row['ledger_seq'] != i):
            raise ValueError('ambiguous ledger')
        keys.add(key)
    return records


def latest(adapter, binding, floor):
    snap = adapter.read()
    if type(snap) is not Snapshot or type(snap.file_id) is not str or not snap.file_id.strip():
        raise SnapshotError('INVALID_SNAPSHOT')
    if snap.binding != binding:
        raise SnapshotError('WRONG_TARGET')
    if not valid_version(adapter, snap.version):
        raise SnapshotError('INVALID_VERSION')
    if floor is not None:
        if type(floor) is not dict or type(floor.get('version')) is not int or floor['version'] < 0:
            raise SnapshotError('INVALID_FLOOR')
        if snap.version < floor['version']:
            raise SnapshotError('STALE', 'stale')
        if type(floor.get('size')) is not int or floor['size'] < 0:
            raise SnapshotError('INVALID_FLOOR')
        if snap.version == floor['version'] and (snap.file_id != floor['file_id'] or len(snap.data)!=floor['size']):
            raise SnapshotError('CHANGED_FILE', 'changed file')
        prefix = snap.data[:floor['size']]
        if digest(prefix) != floor['digest']:
            raise SnapshotError('REWRITTEN_PREFIX', 'rewritten prefix')
    try:
        return snap, lines(snap.data)
    except (ValueError, TypeError, KeyError) as exc:
        raise SnapshotError('INVALID_FORMAT') from exc


def stamp(snap):
    return dict(version=snap.version, file_id=snap.file_id, size=len(snap.data),
                digest=digest(snap.data))


def commit(adapter, binding, floor, row, diagnostic, reserve, *, carried=None):
    """reserve() durably records the local row before the single conditional write.

    The dedicated reference ledger uses contiguous numbers. A production host
    with mixed record types must validate its own sequence and format first.
    """
    result = dict(sync='LOCAL_ONLY', ack=False, readback='NOT_RUN', local=False,
                  destination=asdict(binding), diagnostic=diagnostic)
    def lookup(rows):
        for old in rows:
            if (old['conversation_id'], old['turn_id']) == (row['conversation_id'], row['turn_id']):
                return old
    def save():
        local_commit = reserve(row)
        if local_commit:
            result.update(local_commit)
        result.update(local=True, ledger_seq=row['ledger_seq'])
    if diagnostic['read'] != 'AVAILABLE':
        save()
        result['sync'] = diagnostic['read']
        return result
    try:
        snap, records = latest(adapter, binding, floor)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        diagnostic['actual_read'] = 'FAILED'
        diagnostic['read_failure'] = exc.reason if type(exc) is SnapshotError else 'READ_ERROR'
        result['sync'] = 'READ_FAILED'
        save()
        return result
    diagnostic['actual_read'] = 'OK'
    if snap.version == 0:
        diagnostic['zero_based_versions'] = True
    existing = lookup(records)
    if existing:
        if existing != row:
            raise ValueError('conflicting turn identity')
        save()
        return dict(result, sync='ALREADY_PRESENT', verified=stamp(snap),
                    reconciliation_verified_at_jst=wall())
    if 'previous_assistant_final' in row:
        prev = row['previous_assistant_final']
        seq = prev['in_reply_to_ledger_seq']
        if (not 1 <= seq <= len(records) or records[seq-1]['turn_id'] != prev['in_reply_to_turn_id']
                or records[seq-1]['conversation_id'] != row['conversation_id']):
            result['sync'] = 'UNBOUND_SUPPLEMENT'
            save()
            return result
        # Decide against the same snapshot used for this conditional write.
        if carried is not None and diagnostic['update'] == 'AVAILABLE':
            status = carried(snap, records)
            if status == 'HOLD':
                save()
                return dict(result, sync='UNBOUND_SUPPLEMENT')
            if status == 'EXACT':
                del row['previous_assistant_final'], row['previous_preprocessing_receipt']
            elif status != 'ABSENT':
                raise ValueError('unknown supplement status')
    if row.get('reserved') and row['ledger_seq'] != len(records)+1:
        save()
        return dict(result, sync='CONFLICT')
    row['ledger_seq'] = len(records)+1
    row['reserved'] = True
    save()
    if diagnostic['update'] != 'AVAILABLE':
        return dict(result, sync='UPDATE_'+diagnostic['update'])
    candidate = snap.data + (encode(row)+'\n').encode()
    diagnostic['write_attempted'] = True
    try:
        ack = adapter.replace(snap.version, candidate)
        if (type(ack) is not Ack or ack.binding != binding or ack.success is not True
                or type(ack.version) is not int or ack.version != snap.version+1
                or type(ack.file_id) is not str or not ack.file_id.strip()
                or ack.file_id == snap.file_id):
            result['sync'] = 'ACK_MISSING' if ack is None else 'ACK_INVALID'
        else:
            result.update(sync='ACK_ONLY', ack=True, ack_verified_at_jst=wall(), version=ack.version, file_id=ack.file_id)
    except Conflict:
        result['sync'] = 'CONFLICT'
    except OSError:
        result['sync'] = 'UNKNOWN'
    if not result['ack']:
        # Reconciliation is a read only. Preserve the failure classification.
        try:
            current, rows = latest(adapter, binding, stamp(snap))
            if lookup(rows) == row:
                result['reconciled'] = stamp(current)
                result['reconciliation_verified_at_jst'] = wall()
            else:
                result['reconciliation'] = 'ABSENT_OR_DIFFERENT'
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            result['reconciliation'] = 'UNKNOWN'
        return result
    if diagnostic['readback'] != 'AVAILABLE':
        return result
    diagnostic['readback_attempted'] = True
    try:
        again = adapter.read(version=ack.version, file_id=ack.file_id)
        if (type(again) is Snapshot and again.binding == binding
                and type(again.version) is int and again.version == ack.version
                and type(again.file_id) is str and again.file_id == ack.file_id
                and type(again.data) is bytes and len(again.data) == len(candidate)
                and again.data == candidate):
            result.update(sync='VERIFIED', verified=stamp(again), readback='MATCH',
                          readback_verified_at_jst=wall(),readback_sha256=digest(candidate))
        else:
            result.update(sync='MISMATCH', readback='MISMATCH')
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        result['readback'] = 'FAILED'
    return result

# Part of the scoped PEOS host interface.

# PEOS reference runtime. The host supplies permissions and durable storage.
