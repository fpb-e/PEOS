"""Opt-in FULL host reference. No service calls or hooks are installed.

The trusted host serializes each conversation, supplies current input metadata,
and authorizes the live owner, chat, storage and applied canons. lookup checks
the original body and event against durable state, including pending writes.
A missing or ambiguous record must not be classified as a verified new chat.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Lock

from peos_call_timing import summarize
from peos_voice_route import Origin


PROBES = frozenset(('とりあえず入力', '時間計測用入力', '確認用'))


def _token(value):
    return type(value) is str and bool(value.strip())


def _restore(host):
    """Return a single-use, staged snapshot. Never execute unverified code."""
    version, digest = host.program_pin()
    if type(version) is not int or version < 0 or type(digest) is not str:
        raise ValueError('missing program pin')
    with ThreadPoolExecutor(max_workers=2) as pool:
        ledger = pool.submit(host.fetch_ledger)
        checkpoint = pool.submit(host.fetch_checkpoint)
        actual, raw = host.fetch_program(version)
        if (type(actual) is not int or actual != version or type(raw) is not bytes
                or not raw or sha256(raw).hexdigest() != digest):
            raise ValueError('different program')
        # Host unpacks in a new, private staging directory. Restore never enrolls.
        host.unpack(raw)
        return ledger.result(), checkpoint.result()


def resume_entry(host, event, text, *, origin, source, cold=False, interrupted=False,
                 draft=False, probe_inspector=None):
    """Route once, after the regular exemption and voice routing.

    enroll must atomically check absence and the trusted history floor, use two
    independent matching ledger reads, and reject conflicts. open_existing and
    receive recheck any staged pair under lock before use. receive retains all
    ordinary checks. The probe inspector is only a draft-path option.
    """
    if (origin is not Origin.TEXT or source != 'CURRENT' or not _token(event)
            or not _token(text) or host.authorize(event, text) is not True):
        raise PermissionError('current authorized FULL text required')
    state = host.lookup(event, text)
    if state == 'RELEASED' or state == 'COMMITTED':
        return None
    if state == 'RUNNING':
        return host.poll_existing(event)
    boot = text.strip() == 'PEOS起動'
    if state == 'UNREGISTERED' and boot and interrupted is False:
        return host.enroll(event)
    if state != 'READY':
        raise ValueError('registration or execution unresolved')
    staged = _restore(host) if cold else None
    if boot:
        return host.open_existing(event, staged)
    probe = (text in PROBES and interrupted is False and draft is False
             and callable(probe_inspector))
    return host.receive(event, text, staged, probe_inspector if probe else None)


class ReadbackOutput:
    """Warm resume only. Construct once after verified ledger readback.

    wait_output(execution, timeout_ms) is a read-only host callback. None as
    timeout selects its usual poll budget. Empty output means still pending.
    Neither the original input nor a write callback is available to this reader.
    """
    def __init__(self, execution, event, wait_output):
        if not _token(execution) or not _token(event) or not callable(wait_output):
            raise ValueError('bound execution required')
        self._execution = execution
        self._event = event
        self._wait = wait_output
        self._lock = Lock()
        self._attempts = 0
        self._closed = False

    def read(self):
        with self._lock:
            if self._closed:
                raise ValueError('output already consumed or uncertain')
            self._closed = True
            timeout = 2800 if self._attempts == 0 else None
            self._attempts += 1
            execution, event, output = self._wait(self._execution, timeout)
            if execution != self._execution or event != self._event:
                raise ValueError('different execution or event')
            if output is None:
                self._closed = False
            return output


STAGES = ('prepare', 'receive', 'magi_start', 'ledger_save', 'ledger_readback',
          'magi_adopt', 'generator_received', 'outer_received', 'body_submitted',
          'checkpoint_save', 'checkpoint_readback', 'verified')


def summarize_turn(condition, evidence, marks, calls, *, displayed_ns=None):
    """One completed trace, one monotonic host clock. No missing time is inferred.

    Use None for phases absent on replay. Mark the start of each save
    and independent readback. Record calls as
    (class, operation, before_ns, after_ns). Keep actual counts even on a
    migration. The direct 4/2/2 profile is descriptive, never a quota.
    """
    if (condition not in ('warm', 'cold', 'migration', 'redelivery')
            or evidence not in ('synthetic', 'observed') or set(marks) != set(STAGES)):
        raise ValueError('unknown scope or incomplete trace')
    times = [marks[key] for key in STAGES]
    observed = [t for t in times if t is not None]
    if (times[0] is None or times[-1] is None or any(type(t) is not int or t < 0 for t in observed)
            or observed != sorted(observed)
            or (displayed_ns is not None and
                (type(displayed_ns) is not int or displayed_ns < times[-1]))):
        raise ValueError('inconsistent host clock')
    groups = {'direct': [], 'extra': [], 'development': []}
    for group, operation, before, after in calls:
        if group not in groups:
            raise ValueError('unclassified call')
        groups[group].append((operation, before, after))
    start, end = times[0], times[-1]
    all_calls = [row for rows in groups.values() for row in rows]
    report = summarize(start, end, all_calls)
    counts = {group: {op: sum(row[0] == op for row in rows)
                      for op in ('lookup', 'save', 'readback')}
              for group, rows in groups.items()}
    return dict(report, condition=condition, evidence=evidence, marks_ns=dict(marks),
                since_prepare_ns={k: None if v is None else v-start for k, v in marks.items()},
                intervals_ns={k: None if a is None or b is None else b-a
                              for k, a, b in zip(STAGES[1:], times, times[1:])},
                calls=groups, counts=counts, displayed_ns=displayed_ns,
                direct_422=counts['direct'] == {'lookup': 4, 'save': 2, 'readback': 2})
