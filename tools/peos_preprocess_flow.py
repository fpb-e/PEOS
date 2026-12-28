"""Ordinary text after routing. No installed hook, service, or private data.

The caller authenticates the destination, assigns ordinary turns, validates any
legacy bindings and supplies the adapters below. A Session models a single host
process. A real deployment needs a durable shared journal and a trusted work
directory. Neither a timer nor the existence of a local file is a receipt.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from datetime import datetime
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Protocol
from zoneinfo import ZoneInfo
import zlib


class Hold(Exception):
    """No ordinary answer is authorized. The operation may already exist."""


def require(condition, reason):
    if not condition:
        raise Hold(reason)


def digest(data):
    return sha256(data).hexdigest()


def encode(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode()


def exact(actual, expected):
    return (type(actual) is bytes and len(actual) == len(expected)
            and digest(actual) == digest(expected) and actual == expected)


def unpack(payload, expected):
    """Bound output by the known size and accept exactly one complete stream."""
    require(type(payload) is bytes and type(expected) is bytes, "payload type")
    reader = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        raw = reader.decompress(payload, len(expected) + 1)
    except zlib.error as exc:
        raise Hold("invalid gzip") from exc
    require(reader.eof and not reader.unused_data and not reader.unconsumed_tail
            and exact(raw, expected), "incomplete, excess or changed data")
    return raw


@dataclass(frozen=True)
class Revision:
    destination: str
    version: int
    object_id: str
    sha256: str


@dataclass(frozen=True)
class WriteAck:
    revision: Revision
    key: str
    wire_sha256: str
    byte_count: int


@dataclass(frozen=True)
class Snapshot:
    """Previously authenticated, expanded history. Never recode old lines."""
    revision: Revision
    history: bytes


@dataclass(frozen=True)
class Supplement:
    """Host-confirmed original response and receipt for an earlier turn."""
    conversation_id: str
    ledger_seq: int
    turn_id: str
    idempotency_key: str
    final: str
    receipt: str


@dataclass(frozen=True)
class Turn:
    conversation_id: str
    speaker: str
    ledger_seq: int
    turn_id: str
    idempotency_key: str
    text: str
    observed_at: str
    previous: Supplement | None = None


@dataclass(frozen=True)
class Review:
    role: str
    input_sha256: str
    approved: bool
    finding: str = ""


@dataclass(frozen=True)
class Answer:
    text: str
    revision: Revision
    history_sha256: str
    reviews: tuple[Review, ...]
    generation_sha256: str


class Host(Protocol):
    def head(self) -> Revision: ...
    def update(self, previous: Revision, key: str, payload: bytes) -> WriteAck:
        """Compare-and-swap. Fail if the previous revision has changed."""
        ...

    def lookup(self, previous: Revision, key: str) -> WriteAck | None:
        """Query the original operation after an unknown write outcome."""
        ...

    def fetch(self, confirmed: Revision, destination: Path) -> Revision:
        """Independently retrieve the confirmed version into a new local file."""
        ...

    def confirm_previous(self, previous: Supplement, prior: Snapshot) -> bool:
        """Authenticate a completed answer outside the current replay cache."""
        ...

    def context(self, turn: Turn) -> bytes: ...
    def accept(self, generation_input: bytes) -> str:
        """Return the digest of the bytes received by the generator."""
        ...

    def clock(self) -> datetime: ...
    def render(self, generation_input: bytes, header: str) -> str: ...
    def check(self, answer: str, generation_input: bytes) -> bool: ...


def revision_ok(rev):
    return (type(rev) is Revision and type(rev.version) is int and rev.version >= 0
            and all(type(s) is str and s.strip() for s in
                    (rev.destination, rev.object_id, rev.sha256)))


def complete(future, first_wait):
    """A polling interval is never a completion signal. Do not resubmit."""
    wait([future], timeout=first_wait)
    return future.result()


def check_base(prior, turn):
    old = prior.history
    require(type(old) is bytes and (not old or old.endswith(b"\n"))
            and digest(old) == prior.revision.sha256, "history mismatch")
    previous = turn.previous
    if previous is not None:
        require(type(previous) is Supplement and type(previous.ledger_seq) is int
                and 0 < previous.ledger_seq < turn.ledger_seq
                and previous.conversation_id == turn.conversation_id
                and all(type(value) is str and value.strip()
                        for name, value in asdict(previous).items() if name != "ledger_seq"),
                "supplement binding")
    source_count = 0
    last_number = 0
    # Metadata from earlier schemas can be interleaved with numbered records.
    for line in old.splitlines():
        row = json.loads(line)
        require(type(row) is dict, "unknown record")
        require(row.get("idempotency_key") != turn.idempotency_key,
                "already recorded")
        if row.get("conversation_id") == turn.conversation_id:
            require(row.get("turn_id") != turn.turn_id, "turn conflict")
        if previous is not None:
            if row.get("idempotency_key") == previous.idempotency_key:
                require(row.get("turn_id") == previous.turn_id
                        and row.get("ledger_seq") == previous.ledger_seq
                        and row.get("conversation_id") == previous.conversation_id
                        and row.get("speaker") == turn.speaker, "source conflict")
                source_count += 1
            carried = row.get("previous")
            if carried is not None:
                require(carried.get("idempotency_key") != previous.idempotency_key,
                        "duplicate supplement")
        if "ledger_seq" in row:
            index = row["ledger_seq"]
            require(type(index) is int and last_number < index < turn.ledger_seq,
                    "sequence conflict")
            last_number = index
    require(turn.ledger_seq == last_number + 1, "sequence gap")
    if previous is not None:
        require(source_count == 1, "ambiguous supplement")


def identity(path):
    info = path.lstat()
    require(info.st_uid == os.getuid() and stat.S_ISDIR(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o700, "unsafe readback directory")
    return info.st_dev, info.st_ino, info.st_ctime_ns


def capture(root):
    slot = root / "inbox"
    pins = identity(root), identity(slot)
    require(list(root.iterdir()) == [slot] and not any(slot.iterdir()), "dirty inbox")
    return pins


def read_result(path, expected):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_uid == os.getuid() and info.st_size == len(expected), "file")
        data = f.read(len(expected) + 1)
        require(os.path.samestat(info, path.lstat()) and exact(data, expected), "wire mismatch")
        return data


class Session:
    """Serialize writes. A repeat resumes checks or returns the validated answer.

    Reviewer callbacks receive only a frozen request. Each returns a Review.
    Transport timeouts must be enforced by the host. An uncertain update can
    only be resolved by lookup. Explicit close discards local staging areas.
    """
    def __init__(self, host: Host, reviewers):
        self.host = host
        self.reviewers = dict(reviewers)
        self._lock = Lock()
        self._pending = {}
        self._answers = {}
        self._closed = False

    def close(self):
        with self._lock:
            for state in self._pending.values():
                if "work" in state:
                    state["work"].cleanup()
            self._closed = True

    def _record(self, turn):
        return asdict(turn)

    def _reserve(self, turn, prior, wire, pins):
        """Specialized sessions may require a durable reservation before update."""

    def _review_packet(self, reviews):
        entries = [asdict(r) for r in reviews]
        for entry in entries:
            if not entry["finding"]:
                del entry["finding"]
        return {"reviews": entries}

    def _sync(self, pool, state, turn, prior):
        host = self.host
        base = prior.revision
        key = turn.idempotency_key
        if "revision" in state:
            return state["revision"]
        if "work" not in state:
            remote = pool.submit(host.head)
            check_base(prior, turn)
            head = complete(remote, 0.8)
            require(revision_ok(head) and head == base, "version conflict")
            raw = prior.history + encode(self._record(turn)) + b"\n"
            wire = gzip.compress(raw, compresslevel=4, mtime=0)
            unpack(wire, raw)
            temp = TemporaryDirectory()
            try:
                root = Path(temp.name)
                (root / "inbox").mkdir(mode=0o700)
                pins = capture(root)
                self._reserve(turn, prior, wire, pins)
            except Exception:
                temp.cleanup()
                raise
            # The caller owns the exclusive session lock. Mark before sending.
            self._pending[key] = state
            state.update(work=temp, pins=pins, wire=wire, raw=raw)
            ack = complete(pool.submit(host.update, base, key, wire), 0.35)
        else:
            ack = host.lookup(base, key)

        raw, wire = state["raw"], state["wire"]
        require(type(ack) is WriteAck and ack.key == key and type(ack.byte_count) is int
                and ack.byte_count == len(wire) and ack.wire_sha256 == digest(wire),
                "unbound update receipt")
        result = ack.revision
        require(revision_ok(result) and result.destination == base.destination
                and result.version == base.version + 1 and result.object_id != base.object_id
                and result.sha256 == digest(raw), "update not confirmed")
        root = Path(state["work"].name)
        target = root / "inbox" / "download"
        require(capture(root) == state["pins"], "inbox replaced")
        download = pool.submit(host.fetch, result, target)
        # Verify the acknowledged append independently of the download.
        require(raw == prior.history + encode(self._record(turn)) + b"\n"
                and digest(raw) == result.sha256, "append changed")
        fetched = complete(download, 1.1)
        require(revision_ok(fetched) and fetched == result, "wrong readback revision")
        require(identity(root) == state["pins"][0]
                and identity(target.parent)[:2] == state["pins"][1][:2]
                and list(target.parent.iterdir()) == [target], "readback path changed")
        unpack(read_result(target, wire), raw)
        state["revision"] = result
        state.pop("work").cleanup()
        state.pop("raw")
        state.pop("wire")
        return result

    def _input(self, turn):
        context = self.host.context(turn)
        require(type(context) is bytes, "context unavailable")
        return encode({"turn": self._record(turn), "context_hex": context.hex()})

    def _prepare(self, state, turn, prior, roles):
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _ in range(2):
                data = self._input(turn)
                jobs = [(name, pool.submit(fn, data)) for name, fn in roles]
                revision = self._sync(pool, state, turn, prior)
                reviews = tuple(job.result() for _, job in jobs)
                if self._input(turn) != data:
                    continue
                for (name, _), review in zip(jobs, reviews):
                    require(type(review) is Review and review.role == name
                            and review.approved is True and review.input_sha256 == digest(data),
                            "review incomplete or stale")
                return data, reviews, revision
        raise Hold("unstable review input")

    def dispatch(self, turn: Turn, prior: Snapshot) -> Answer:
        """Route every ordinary utterance identically, regardless of content."""
        with self._lock:
            try:
                return self._dispatch(turn, prior)
            except Hold:
                raise
            except Exception as exc:
                raise Hold("incomplete processing") from exc

    def _dispatch(self, turn, prior):
        require(not self._closed, "closed")
        require(type(turn) is Turn and type(prior) is Snapshot and revision_ok(prior.revision)
                and type(prior.history) is bytes
                and type(turn.ledger_seq) is int and turn.ledger_seq > 0
                and all(type(item) is str and item.strip() for name, item in asdict(turn).items()
                        if name not in ("ledger_seq", "previous")), "invalid request")
        observed = datetime.fromisoformat(turn.observed_at)
        require(observed.utcoffset() is not None, "missing observation zone")
        key = turn.idempotency_key
        request_id = digest(encode({"turn": asdict(turn), "base": asdict(prior.revision),
                                    "prefix": digest(prior.history)}))
        if key in self._answers:
            saved_id, answer = self._answers[key]
            require(saved_id == request_id, "replay conflict")
            return answer
        if turn.previous is not None:
            previous = turn.previous
            require(type(previous) is Supplement, "supplement type")
            earlier = self._answers.get(previous.idempotency_key)
            if earlier is None:
                require(self.host.confirm_previous(previous, prior) is True,
                        "unverified historical response")
            else:
                answer = earlier[1]
                require(answer.text == previous.final
                        and answer.revision.destination == prior.revision.destination
                        and answer.generation_sha256 == previous.receipt, "response mismatch")
        roles = tuple(self.reviewers.items())
        require(len(roles) == 3 and all(type(name) is str and name.strip() == name
                and name and callable(fn) for name, fn in roles), "three roles")
        state = self._pending.get(key, {"request": request_id})
        require(state["request"] == request_id, "operation conflict")
        if "packet" not in state:
            data, reviews, revision = self._prepare(state, turn, prior, roles)
            packet = encode({"request": json.loads(data), "revision": asdict(revision),
                             **self._review_packet(reviews)})
            state.update(packet=packet, data=data, reviews=reviews, revision=revision)
            accepted = self.host.accept(packet)
            require(type(accepted) is str and accepted == digest(packet),
                    "unconfirmed generation input")
            require(self._input(turn) == data, "generation input changed")
            stamp = self.host.clock()
            require(stamp.utcoffset() is not None and stamp >= observed, "response clock")
            state["header"] = stamp.astimezone(ZoneInfo("Asia/Tokyo")).strftime(
                "**%Y-%m-%d %H:%M:%S JST**")
        require("header" in state, "unresolved generator receipt or clock")
        data, packet, header = state["data"], state["packet"], state["header"]
        require(self._input(turn) == data, "frozen input changed")
        body = self.host.render(packet, header)
        require(type(body) is str and body.strip(), "empty answer")
        text = header + "\n\n" + body
        require(self.host.check(text, packet) is True and self._input(turn) == data,
                "final check failed")
        answer = Answer(text, state["revision"], state["revision"].sha256,
                        state["reviews"], digest(packet))
        self._answers[key] = (request_id, answer)
        del self._pending[key]
        return answer
