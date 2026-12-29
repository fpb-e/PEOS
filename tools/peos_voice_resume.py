"""Reconcile an explicitly recorded voice-only suffix before the next FULL text.

The trusted adapter may implement voice_batches(binding, cid, base, target).
Given two snapshot stamps it must return, from its independent authenticated
voice journal, a sequence of (Ack, events) pairs, one per acknowledged CAS.
It must never derive these events from the candidate ledger or the prompt.
There is no automatic logging of live audio and no write on this path.
"""
from dataclasses import dataclass

from peos_restart import Hold
from peos_scoped_ledger import Ack, Snapshot, digest, encode, lines, stamp
from peos_voice_route import Origin


@dataclass(frozen=True)
class VoiceEvent:
    turn_id: str
    origin: Origin
    transcript: str
    assistant: str | None = None


def _check(test):
    if not test:
        raise Hold('unverified voice advance')


def _text(value):
    return type(value) is str and bool(value.strip())


def _suffix(cid, count, events):
    _check(_text(cid) and type(events) in (list, tuple) and events)
    for index, event in enumerate(events, 1):
        _check(type(event) is VoiceEvent and _text(event.turn_id)
               and event.origin in (Origin.VOICE, Origin.VOICE_TRANSCRIPT)
               and _text(event.transcript)
               and (event.assistant is None or _text(event.assistant)))
        # No text processing receipt or inferred observation time.
        row = dict(conversation_id=cid, turn_id=event.turn_id, ledger_seq=count+index,
                   user_turn_observed_at_jst=None, voice_transcript=event.transcript,
                   voice_assistant=event.assistant, origin=event.origin.name,
                   typed_delta=dict(kind='VOICE_BATCH', index=index, count=len(events)))
        yield (encode(row)+'\n').encode()


def build_voice_batch(base, cid, events):
    """Encode one batch for a host-authorized import. No I/O or implied ACK."""
    _check(type(base) is Snapshot)
    raw = base.data + b''.join(_suffix(cid, len(lines(base.data)), events))
    lines(raw)  # Includes uniqueness against the prior conversation.
    return raw


def verify_advance(adapter, cid, prior, snap, rows):
    """Return approved ledger ranges only after complete, independent readback."""
    source = getattr(adapter, 'voice_batches', None)
    start = prior['remote']
    version, file_id = start['version'], start['file_id']
    count, size = prior['count'], start['size']
    _check(callable(source) and adapter.binding == snap.binding and snap.version > version
           and snap.file_id != file_id and len(rows) > count and len(snap.data) > size
           and digest(snap.data[:size]) == start['digest']
           and snap.data[:size].count(b'\n') == count)
    batches = source(snap.binding, cid, dict(start), stamp(snap))
    _check(type(batches) in (list, tuple) and len(batches) == snap.version-version)
    ranges = list(prior.get('voice', []))
    for ack, events in batches:
        _check(type(ack) is Ack and ack.success is True and ack.binding == snap.binding
               and type(ack.version) is int and ack.version == version+1
               and _text(ack.file_id) and ack.file_id != file_id)
        expected = b''.join(_suffix(cid, count, events))
        _check(snap.data.startswith(expected, size))
        size += len(expected)
        version, file_id = ack.version, ack.file_id
        ranges.append([count+1, count+len(events)])
        count += len(events)
    _check((count, size, file_id) == (len(rows), len(snap.data), snap.file_id))
    again = adapter.read(version=version, file_id=file_id)
    _check(type(again) is Snapshot and type(again.version) is int
           and type(again.data) is bytes and again == snap)
    return ranges


def voice_ids(rows, cid, ranges, cut):
    """Only previously approved ranges are outside the ordinary text journal."""
    ids = set()
    for first, last in ranges:
        _check(type(first) is int and type(last) is int and cut < first <= last <= len(rows))
        for index, row in enumerate(rows[first-1:last], 1):
            _check(row['conversation_id'] == cid and row['typed_delta'] ==
                   dict(kind='VOICE_BATCH', index=index, count=last-first+1))
            ids.add(row['turn_id'])
        cut = last
    return ids
