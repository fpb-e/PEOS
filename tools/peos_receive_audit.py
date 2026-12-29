"""Measure FULL receive attempts against a separate, pre-existing source list.

The reference is a host export or a test plan, not a join of successful receipts.
No timestamps, user messages, session secrets or transport URLs are required.
"""
import argparse
import collections
import json
import os
from pathlib import Path
import re

ROLES = {'MELCHIOR', 'BALTHASAR', 'CASPER'}
MODES = {'FATHER', 'MOTHER', 'GENERAL'}
SHA = re.compile('[0-9a-f]{64}')


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _key(row):
    _check(type(row) is dict, 'object required')
    key = tuple(row.get(f) for f in ('mode','cid','event'))
    _check(all(type(s) is str and s.strip() for s in key) and key[0] in MODES,
           'mode, authenticated conversation and event required')
    return key


def _pair(a, b):
    return type(a) is str and bool(SHA.fullmatch(a)) and a == b


def _sync(row):
    return (row.get('ack') is True and type(row.get('seq')) is int and row['seq'] > 0
            and type(row.get('writes')) is int and row['writes'] == 1
            and _pair(row.get('stored'), row.get('readback')))


def _handoff(row):
    roles = row.get('roles')
    return (type(roles) is list and len(roles) == 3 and all(type(x) is str for x in roles)
            and set(roles) == ROLES and _pair(row.get('input_sha256'), row.get('received_sha256')))


def collect(rows):
    result = []
    for line in rows:
        if line.strip():
            result.append(json.loads(line))
    return result


def append(path, record):
    """Append one observation to a private, host-controlled file outside workdir."""
    import fcntl
    _key(record)
    data = (json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n').encode()
    path = Path(path)
    _check(path.is_absolute() and path.resolve() == path, 'explicit evidence path required')
    fd = os.open(path, os.O_APPEND|os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600)
    try:
        import stat
        s = os.fstat(fd)
        _check(s.st_nlink == 1 and stat.S_ISREG(s.st_mode) and s.st_mode & 0o077 == 0
               and s.st_uid == os.getuid(), 'private evidence file required')
        fcntl.flock(fd, fcntl.LOCK_EX)
        _check(os.write(fd, data) == len(data), 'short audit record')
        os.fsync(fd)
    finally:
        os.close(fd)


def _first_answer(rows):
    """A later delivery cannot supply the first delivery's missing boundary."""
    called = False
    for row in rows:
        stage = row['stage']
        if row.get('replay') or stage in ('duplicate', 'backfill'):
            return False
        if stage == 'response':
            return True
        if stage == 'receive':
            if called:
                return False
            called = True
    return False


def _rates(box):
    for name in ('called', 'synced', 'handoff'):
        box[name+'_rate'] = box[name]/box['expected']
    box['sync_per_call'] = box['synced']/box['called'] if box['called'] else None
    n = box['model_expected']
    for name in ('spontaneous', 'model_synced'):
        box[name+'_rate'] = box[name]/n if n else None
    reached = box['spontaneous'] + box['assisted']
    box['model_sync_per_call'] = box['model_synced']/reached if reached else None


def summarize(plan, trace):
    """A first delivery has one denominator slot. A retry cannot heal a missed turn.

    The independent host sets selection='model' or 'program' in advance. Old
    plans with no selection field remain eligible for mechanical metrics only.
    For a model trial the host must log 'response' at the first answer, in
    order with the receive and sync observations. A 'permission' record marks
    an intervening permission check, not a grant. Only an explicit 'miss'
    identifies an omission. Missing evidence stays in the denominator.
    """
    planned = {}
    for entry in plan:
        k = _key(entry)
        _check(k not in planned, 'duplicate source event')
        _check(type(entry.get('after_restart')) is bool, 'classify before dispatch')
        _check('selection' not in entry or entry['selection'] in ('model', 'program'),
               'invalid selection source')
        planned[k] = entry['after_restart'], entry.get('selection') == 'model'
    _check(planned, 'missing independent input')
    events = collections.defaultdict(list)
    seq_owners = collections.defaultdict(set)
    for row in trace:
        k = _key(row)
        _check(k in planned, 'observation outside reference set')
        _check(row.get('stage') in ('receive','sync','duplicate','backfill','error','miss','startup_error',
                                    'permission','response'),
               'unknown event stage')
        _check(type(row.get('replay', False)) is bool, 'invalid delivery flag')
        events[k].append(row)
        if row['stage'] == 'sync' and _sync(row):
            seq_owners[(k[1], row['seq'])].add(k)
    groups = {}
    totals = collections.defaultdict(collections.Counter)
    problems = []
    for k, (cold, model) in planned.items():
        group = 'restart' if cold else 'normal'
        box = groups.setdefault(k[0], {}).setdefault(group, dict(
            expected=0, called=0, synced=0, handoff=0, replays=0, duplicate_writes=0,
            unverified_replays=0, backfills=0, model_expected=0, model_synced=0,
            spontaneous=0, assisted=0, permission_pending=0, missed=0, unobserved=0,
            startup_failures=0))
        box['expected'] += 1
        received = synced = handoff = closed = False
        permission = False
        failure = None
        sequence = None
        for row in events[k]:
            stage = row['stage']
            if row.get('replay'):
                closed = True
            if stage == 'permission':
                if not closed and not received:
                    permission = True
            elif stage == 'response':
                closed = True
            elif stage == 'backfill':
                box['backfills'] += 1
                closed = True
            elif stage in ('error','miss','startup_error'):
                if not closed:
                    failure = stage
                closed = True
            elif stage == 'receive':
                if received or closed:
                    closed = True
                else:
                    received = True
            elif stage == 'sync':
                if not received or closed:
                    if synced or row.get('replay'):
                        box['duplicate_writes'] += int(bool(row.get('writes')))
                    closed = True
                    continue
                sequence = row.get('seq')
                synced = _sync(row) and len(seq_owners[(k[1],sequence)]) == 1
                handoff = synced and _handoff(row)
                closed = True
            else:
                box['replays'] += 1
                if type(row.get('writes')) is not int or row['writes'] != 0:
                    box['duplicate_writes'] += int(bool(row.get('writes')))
                    box['unverified_replays'] += 1
                elif not synced or row.get('seq',sequence) != sequence:
                    box['unverified_replays'] += 1
                closed = True
        reason = 'missed_receive'
        if model:
            box['model_expected'] += 1
            if received and not _first_answer(events[k]):
                received = synced = handoff = False
                outcome, reason = 'unobserved', 'response_unverified'
            elif received:
                outcome = 'assisted' if permission else 'spontaneous'
            elif failure == 'startup_error':
                outcome, reason = 'startup_failures', 'startup_error'
            elif permission:
                outcome = reason = 'permission_pending'
            elif failure == 'miss':
                outcome = 'missed'
            else:
                outcome, reason = 'unobserved', 'receive_unobserved'
            box[outcome] += 1
            box['model_synced'] += int(synced)
        box['called'] += int(received)
        box['synced'] += int(synced)
        box['handoff'] += int(handoff)
        if not handoff:
            problems.append(dict(mode=k[0],cid=k[1],event=k[2],group=group,
                reason=reason if not received else 'sync_unverified' if not synced else 'handoff_unverified'))
    for table in groups.values():
        for group, box in table.items():
            totals[group].update(box)
            _rates(box)
    for box in totals.values():
        _rates(box)
    return dict(schema='FULL_RECEIVE_AUDIT_1', groups=groups, totals=dict(totals), exceptions=problems)


def audit_files(plan, trace):
    source, journal = Path(plan), Path(trace)
    _check(not journal.exists() or not source.samefile(journal), 'independent source required')
    with source.open(encoding='utf-8') as f:
        baseline = collect(f)
    with journal.open(encoding='utf-8') as f:
        observations = collect(f)
    return summarize(baseline, observations)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('trace', type=Path)
    args = parser.parse_args()
    print(json.dumps(audit_files(args.plan, args.trace),ensure_ascii=False,indent=2))
