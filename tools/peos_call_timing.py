"""One host-side monotonic clock for one ledger operation or dispatch.

Wrap the trusted adapter in TimedLedger immediately before dispatch and take
report() after it returns. Neither requests nor responses are copied. Elapsed
call time includes transport and scheduling. It is not server CPU time.
"""
from threading import Lock
from time import monotonic_ns


def _union(intervals):
    end = total = 0
    for start, stop in sorted(intervals):
        total += max(0, stop - max(start, end))
        end = max(stop, end)
    return total


def summarize(start_ns, end_ns, intervals):
    """Intervals are (operation, before_ns, after_ns) on the same host clock."""
    if not all(type(t) is int for t in (start_ns, end_ns)) or not 0 <= start_ns <= end_ns:
        raise ValueError('invalid measurement window')
    groups = {'lookup': [], 'save': [], 'readback': []}
    for operation, before, after in intervals:
        if (operation not in groups or type(before) is not int or type(after) is not int
                or not start_ns <= before <= after <= end_ns):
            raise ValueError('unknown operation or out-of-window interval')
        groups[operation].append((before, after))
    wait = _union(span for spans in groups.values() for span in spans)
    elapsed = end_ns - start_ns
    return dict(total_ns=elapsed, wait_ns=wait, outside_calls_ns=elapsed-wait,
                by_operation_ns={key: _union(group) for key, group in groups.items()})


class TimedLedger:
    """Transparent wrapper. Errors propagate and failed calls still count as waits."""
    def __init__(self, adapter, *, clock=monotonic_ns):
        self._adapter = adapter
        self._clock = clock
        self._lock = Lock()
        self._active = 0
        self._intervals = []
        self._start = clock()

    def __getattr__(self, name):
        return getattr(self._adapter, name)

    def _measure(self, operation, fn, *args, **kwargs):
        with self._lock:
            self._active += 1
        before = self._clock()
        try:
            return fn(*args, **kwargs)
        finally:
            after = self._clock()
            with self._lock:
                self._intervals.append((operation, before, after))
                self._active -= 1

    def read(self, *args, **kwargs):
        operation = 'readback' if args or kwargs else 'lookup'
        return self._measure(operation, self._adapter.read, *args, **kwargs)

    def replace(self, version, data):
        return self._measure('save', self._adapter.replace, version, data)

    def report(self):
        with self._lock:
            if self._active:
                raise ValueError('ledger call in progress')
            end = self._clock()
            intervals = tuple(sorted(self._intervals, key=lambda row: row[1]))
        return dict(start_ns=self._start, end_ns=end, intervals=intervals,
                    **summarize(self._start, end, intervals))
