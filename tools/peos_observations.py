"""Classify verified observations without authorizing actions or contacting a device."""
from dataclasses import dataclass
from unicodedata import category, normalize


@dataclass(frozen=True)
class ClockComparison:
    differences: tuple[int, ...]
    running: tuple[int, ...]
    max_absolute: int
    total_absolute: int
    within_limits: bool


def compare_clocks(samples, *, interval_limit, cumulative_limit):
    """Compare (clock origin, wall ms, monotonic ms) at consecutive boundaries.

    No interpolation across an unknown origin. This only checks the supplied
    samples. It cannot establish what happened between them.
    """
    if any(type(v) is not int or v < 0 for v in (interval_limit, cumulative_limit)):
        raise ValueError("nonnegative integer limits required")
    if type(samples) not in (tuple, list) or len(samples) < 2:
        raise ValueError("missing boundaries")
    points = []
    for row in samples:
        if type(row) not in (list, tuple) or len(row) != 3:
            raise ValueError("invalid boundary")
        origin, wall, mono = row
        if type(origin) is not str or not origin.strip() or origin != samples[0][0]:
            raise ValueError("unknown or changed clock origin")
        if any(type(v) is not int or v < 0 for v in (wall, mono)):
            raise ValueError("invalid clock")
        if points and (mono <= points[-1][1] or wall < points[-1][0]):
            raise ValueError("inconsistent order")
        points.append((wall, mono))
    offsets = [wall - mono for wall, mono in points]
    differences = tuple(b - a for a, b in zip(offsets, offsets[1:]))
    running = tuple(value - offsets[0] for value in offsets[1:])
    peak = max(map(abs, running))
    ok = max(map(abs, differences)) <= interval_limit and peak <= cumulative_limit
    return ClockComparison(differences, running, peak, sum(map(abs, differences)), ok)


def reviewer_pair(value):
    """Validate the original container before conversion. Identity is external."""
    if type(value) not in (list, tuple) or len(value) != 2:
        raise ValueError("expected an ordered pair")
    canonical = []
    for item in value:
        if type(item) is not str:
            raise ValueError("non-text identifier")
        key = normalize("NFKC", item).casefold()
        if (not key or key.strip() != key or key[0] in "=+-@"
                or any(category(c).startswith("C") for c in key)):
            raise ValueError("invalid identifier")
        canonical.append(key)
    if canonical[0] == canonical[1]:
        raise ValueError("same identifier")
    return tuple(value)


def observation_status(*, accepted, released, received, completed, stopped, valid):
    """A hold never erases prior observations. No unobserved negative is inferred."""
    facts = accepted, released, received, completed
    if any(v is not None and type(v) is not bool for v in facts):
        return "HOLD"
    if stopped is not False or valid is not True:
        return "HOLD"
    for index, fact in enumerate(facts):
        if fact is True and any(x is not True for x in facts[:index]):
            return "HOLD"
    if completed:
        return "OBSERVED_COMPLETION"
    if received:
        return "OBSERVED_RECEIPT"
    if released:
        return "RELEASE_CONFIRMED"
    if accepted:
        return "ACCEPTED_ONLY"
    return "UNKNOWN"

