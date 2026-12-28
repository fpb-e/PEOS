"""Explicit FULL-mode handoff into the ordinary preprocessing session.

A trusted host routes fixed boot and exemptions separately, supplies its latest
authenticated floor, checks owner access and tracks unresolved operations across
processes. Never derive these inputs from message text. This reference accepts
one append per revision after the floor. It holds an interrupted or stale tab
for host recovery instead of reinstalling over its work directory.
"""
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from threading import Lock
from typing import Protocol
from uuid import uuid4
import zlib

from peos_preprocess_flow import (Hold, Host, Revision, Session, Snapshot, Supplement, Turn,
                                  digest, encode, exact, identity, read_result,
                                  require, revision_ok)


ROLES = frozenset(("MELCHIOR", "BALTHASAR", "CASPER"))


class TabHost(Host, Protocol):
    def authorize_tab(self, speaker, destination, mode) -> bool:
        """Check verified owner, FULL access and authorization to use this ledger."""
        ...

    def pending_write(self, speaker, destination) -> bool:
        """Include unresolved work left by other processes and interrupted starts."""
        ...


def _object(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate field")
    return value


def _token(value):
    return type(value) is str and value.strip() == value and bool(value)


def _read(host, revision, path, limit):
    received = host.fetch(revision, path)
    require(revision_ok(received) and received == revision, "unbound retrieval")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid() and 0 < info.st_size <= limit, "unsafe download")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        require(os.path.samestat(info, os.fstat(f.fileno())), "download replaced")
        wire = f.read(info.st_size + 1)
    require(len(wire) == info.st_size, "truncated download")
    if wire.startswith(b"\x1f\x8b"):
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = stream.decompress(wire, limit + 1)
        require(stream.eof and not stream.unused_data and not stream.unconsumed_tail
                and len(raw) <= limit, "incomplete or excessive gzip")
    else:
        raw = wire
    require(raw.endswith(b"\n") and digest(raw) == revision.sha256, "changed history")
    return wire, raw, info


def _history(host, floor, revision, raw, speaker):
    """The floor is immutable. Validate each subsequent operation by logical ID."""
    require(raw.startswith(floor.history), "history changed")
    seen, turns, keys = set(), set(), set()
    number = 0
    last = None
    offset = 0
    prefix = sha256()
    version = floor.revision.version
    objects = {revision.object_id}
    for line in raw[:-1].split(b"\n"):
        row = json.loads(line.decode("utf-8"), object_pairs_hook=_object)
        require(type(row) is dict, "invalid record")
        cid = row.get("conversation_id")
        tid = row.get("turn_id")
        key = row.get("idempotency_key")
        seq = row.get("ledger_seq")
        if offset >= len(floor.history):
            base = Revision(**row["base_revision"])
            require(revision_ok(base) and base.destination == revision.destination
                    and base.version == version and base.sha256 == prefix.hexdigest()
                    and base.object_id not in objects
                    and (version != floor.revision.version or base == floor.revision),
                    "changed prior revision")
            objects.add(base.object_id)
            version += 1
            require(type(seq) is int and seq == number + 1
                    and all(_token(x) for x in (cid, tid, key))
                    and tid not in turns and key not in keys and row.get("speaker") == speaker
                    and type(row.get("text")) is str and row["text"].strip()
                    and datetime.fromisoformat(row["observed_at"]).utcoffset() is not None
                    and "assistant_final_supplements" not in row
                    and "preprocessing_receipt_supplements" not in row, "invalid append")
            previous = row["previous"]
            if cid not in seen:
                require(row["previous_receipt_status"] == "NEW_CONVERSATION"
                        and previous is None and row["previous_assistant_final"] is None
                        and row["previous_preprocessing_receipt"] is None, "unexpected prior")
            else:
                require(last and last.get("conversation_id") == cid
                        and last.get("speaker") == speaker
                        and row["previous_receipt_status"] == "BOUND"
                        and type(previous) is dict and type(previous.get("ledger_seq")) is int
                        and previous == {k: last[k] for k in
                                         ("conversation_id", "ledger_seq", "turn_id", "idempotency_key")}
                        and _token(row["previous_preprocessing_receipt"])
                        and type(row["previous_assistant_final"]) is str
                        and row["previous_assistant_final"].strip(), "broken prior binding")
                evidence = Supplement(**previous, final=row["previous_assistant_final"],
                                      receipt=row["previous_preprocessing_receipt"])
                require(host.confirm_previous(evidence, Snapshot(base, raw[:offset])) is True,
                        "unconfirmed historical response or receipt")
        if "ledger_seq" in row:
            require(type(seq) is int and seq > number, "ambiguous sequence")
            number, last = seq, row
        seen.add(cid)
        turns.add(tid)
        keys.add(key)
        prefix.update(line + b"\n")
        offset += len(line) + 1
    require(number > 0 and version == revision.version, "missing revision")
    return number, seen, turns, keys


def _save(folder, name, value):
    """Exclusive, durable local evidence. Never replace an unresolved reservation."""
    with (folder / name).open("xb") as stream:
        stream.write(encode(value) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def open_new_tab(host: TabHost, reviewers, *, floor, workspace, speaker, new_tab,
                 max_bytes=64 * 1024 * 1024):
    """Obtain two independent copies of the pinned head. No ledger writes."""
    try:
        require(new_tab is True and _token(speaker) and type(floor) is Snapshot
                and revision_ok(floor.revision) and type(floor.history) is bytes
                and floor.history.endswith(b"\n") and digest(floor.history) == floor.revision.sha256
                and type(max_bytes) is int and max_bytes > 0, "invalid new tab request")
        base = floor.revision
        require(host.authorize_tab(speaker, base.destination, "FULL") is True
                and host.pending_write(speaker, base.destination) is False, "not a fresh start")
        folder = Path(workspace)
        folder.mkdir(mode=0o700, exist_ok=False)
        pin = identity(folder)[:2]
        head = host.head()
        require(revision_ok(head) and head.destination == base.destination
                and (head == base or head.version > base.version and head.object_id != base.object_id),
                "untrusted head")
        first, second = folder / "first", folder / "second"
        wire, raw, left = _read(host, head, first, max_bytes)
        other, again, right = _read(host, head, second, max_bytes)
        require(not os.path.samestat(left, right) and exact(wire, other) and exact(raw, again),
                "independent copies required")
        number, seen, turns, keys = _history(host, floor, head, raw, speaker)
        current = host.head()
        require(revision_ok(current) and current == head
                and host.pending_write(speaker, base.destination) is False
                and host.authorize_tab(speaker, base.destination, "FULL") is True
                and identity(folder)[:2] == pin, "unstable history")
        for path, saved in ((first, left), (second, right)):
            current = path.lstat()
            require(os.path.samestat(saved, current) and current.st_ctime_ns == saved.st_ctime_ns,
                    "download replaced")
            read_result(path, wire)
        cid = uuid4().hex
        require(cid not in seen, "conversation collision")
        _save(folder, "anchor.json", dict(conversation_id=cid, speaker=speaker,
              revision=asdict(head), ledger_seq=number, wire_sha256=digest(wire)))
        return _Tab(host, reviewers, folder, pin, speaker, cid, Snapshot(head, raw),
                    number, turns, keys)
    except Hold:
        raise
    except Exception as exc:
        raise Hold("new tab initialization failed") from exc


class _Tab(Session):
    def __init__(self, host, reviewers, folder, pin, speaker, cid, snapshot, number, turns, keys):
        super().__init__(host, reviewers)
        self._folder, self._pin, self._speaker = folder, pin, speaker
        self._cid, self._snapshot, self._number = cid, snapshot, number
        self._turns, self._keys = turns, keys
        self._previous = self._active = None
        self._completed = {}
        self._gate = Lock()

    @property
    def conversation_id(self):
        return self._cid

    @property
    def next_seq(self):
        return self._number + 1

    def _record(self, turn):
        row = asdict(turn)
        previous = row["previous"]
        row.update(base_revision=asdict(self._snapshot.revision),
                   previous_receipt_status="BOUND" if previous else "NEW_CONVERSATION",
                   previous_assistant_final=previous.pop("final") if previous else None,
                   previous_preprocessing_receipt=previous.pop("receipt") if previous else None)
        return row

    def _reserve(self, turn, prior, wire, pins):
        require(self.host.authorize_tab(self._speaker, prior.revision.destination, "FULL") is True
                and self.host.pending_write(self._speaker, prior.revision.destination) is False
                and identity(self._folder)[:2] == self._pin, "workspace, access or pending state changed")
        _save(self._folder, f"{turn.ledger_seq}.reserved.json",
              dict(row=self._record(turn), base=asdict(prior.revision),
                   wire_sha256=digest(wire), readback_directory=pins))

    def _review_packet(self, reviews):
        require(all(type(r.finding) is str and r.finding.strip() for r in reviews),
                "missing finding")
        packet = super()._review_packet(reviews)
        packet["reviews_sha256"] = digest(encode(packet["reviews"]))
        return packet

    def dispatch(self, turn_id, idempotency_key, text, observed_at, *, previous=None):
        """Only ordinary text. Repeat the exact request to reconcile an uncertain update."""
        with self._gate:
            try:
                return self._ordinary(turn_id, idempotency_key, text, observed_at, previous)
            except Hold:
                raise
            except Exception as exc:
                raise Hold("unverified tab operation") from exc

    def _ordinary(self, tid, key, text, observed, previous):
        prior = self._snapshot
        require(not self._closed and identity(self._folder)[:2] == self._pin
                and self.host.authorize_tab(self._speaker, prior.revision.destination, "FULL") is True
                and set(self.reviewers) == ROLES and _token(tid) and _token(key)
                and type(text) is str and text.strip() and _token(observed)
                and datetime.fromisoformat(observed).utcoffset() is not None
                and (previous is None or type(previous) is Supplement
                     and type(previous.ledger_seq) is int), "invalid ordinary request")
        request = (tid, key, text, observed, previous)
        if key in self._completed:
            saved, answer = self._completed[key]
            require(saved == request, "conflicting replay")
            return answer
        require(tid not in self._turns and key not in self._keys
                and (self._active is None or self._active == request), "pending or duplicate operation")
        require(previous == self._previous and
                (previous is None or self.host.confirm_previous(previous, prior) is True),
                "unconfirmed previous answer")
        turn = Turn(self._cid, self._speaker, self.next_seq, tid, key, text, observed, previous)
        self._active = request
        answer = super().dispatch(turn, prior)
        history = prior.history + encode(self._record(turn)) + b"\n"
        require(digest(history) == answer.history_sha256, "unexpected result")
        self._snapshot = Snapshot(answer.revision, history)
        self._number = turn.ledger_seq
        self._turns.add(tid)
        self._keys.add(key)
        self._previous = Supplement(self._cid, self._number, tid, key, answer.text,
                                    answer.generation_sha256)
        self._completed[key] = request, answer
        self._active = None
        return answer
