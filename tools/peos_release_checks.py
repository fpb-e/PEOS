"""Pure, public checks for evidence supplied by an authorized host.

No device probing, question bank, authorization, reissue or outbound transport.
A result only classifies the supplied evidence. The host verifies its provenance.
"""
from dataclasses import dataclass
from enum import Enum
from math import isfinite


class Outcome(Enum):
    HOLD = 'hold'
    LOOKUP = 'lookup_only'
    ACK = 'received'
    ELIGIBLE = 'eligible_for_review'
    VERIFIED = 'evidence_matches'


def answer_key(identifier, position):
    """Preserve ID type and spelling across calls and sorting."""
    if type(position) is not int or position < 0:
        raise ValueError('position')
    if type(identifier) is int:
        return (0, identifier, position)
    if type(identifier) is str and identifier.strip():
        return (1, identifier, position)
    raise ValueError('identifier')


@dataclass(frozen=True)
class Resources:
    logical: int
    available: int
    cpu_quota: object
    memory: int
    free: int
    memory_limit: object
    used: int

    def consistent(self):
        whole = (self.logical, self.available, self.memory, self.free, self.used)
        if any(type(x) is not int for x in whole):
            return False
        if not (0 < self.available <= self.logical and 0 <= self.free <= self.memory
                and self.memory > 0 and 0 <= self.used <= self.memory):
            return False
        cpu = self.cpu_quota
        if cpu != 'unbounded' and not (type(cpu) in (int, float) and
                0 < cpu <= self.logical and isfinite(cpu)):
            return False
        limit = self.memory_limit
        return limit == 'unbounded' or (type(limit) is int and limit > 0 and self.used <= limit)


def first_check(resources, *, measured_input, reserve, window, approved, consumed):
    """Preflight for one ungraded check. This does not authorize formal use."""
    if consumed is not False:
        return Outcome.LOOKUP
    counts = (measured_input, reserve, window)
    if (not isinstance(resources, Resources) or not resources.consistent()
            or any(type(x) is not int or x <= 0 for x in counts)
            or measured_input + reserve > window):
        return Outcome.HOLD
    return Outcome.ELIGIBLE if approved() is True else Outcome.HOLD


def first_display(*, started, received, first, stored, input_after_start, complete_audit):
    """Compare immutable first-display evidence. No later replacement is accepted."""
    if started is not True or input_after_start is not True or complete_audit is not True:
        return Outcome.HOLD
    if any(type(b) is not bytes or not b for b in (received, first, stored)):
        return Outcome.HOLD
    return Outcome.VERIFIED if received == first == stored else Outcome.HOLD


def notification(*, generation_current, outside_record, right_taken, same_receipt):
    """Independent receipt lookup survives suspension. No return value requests a send."""
    if same_receipt is True:
        return Outcome.ACK
    if right_taken is not False or same_receipt is not False:
        return Outcome.LOOKUP
    if generation_current is not True or outside_record is not True:
        return Outcome.HOLD
    return Outcome.ELIGIBLE


def join_status(reply, receipt, identity, expected_header):
    """Report independent states without filling gaps from a later observation."""
    if (type(identity) is not tuple or len(identity) != 3 or type(identity[1]) is not int
            or identity[1] <= 0 or any(type(x) is not str or not x.strip()
                                    for x in (identity[0], identity[2]))):
        raise ValueError('invalid conversation key')
    def tied(record):
        if type(record) is not dict:
            return False
        return (type(record.get('sequence')) is int and
                (record.get('conversation'), record['sequence'], record.get('turn')) == identity)
    body = reply.get('body') if tied(reply) else None
    final = type(body) is str and bool(body.strip())
    proof = tied(receipt) and receipt.get('checked') is True
    header = None
    if final and proof and type(expected_header) is str and expected_header:
        header = body.splitlines()[0] == expected_header == receipt.get('header')
    return dict(final=final, receipt=proof, header=header)

