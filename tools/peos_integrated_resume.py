"""Opt-in, single-process model for a bound, already registered conversation.

The trusted store survives replacement of the client. It models CAS, independent
reads and a host lease, not a storage driver, authentication or crash durability.
The only ledger payload in a checkpoint is one gzip member. A RELEASED record
prevents another emission but does not establish delivery to a device.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
import gzip
from threading import Lock

import peos_preprocess_flow as flow
from peos_preprocess_flow import Hold, Revision, Snapshot, digest, encode, require, unpack


@dataclass(frozen=True)
class Point:
    slot: str
    generation: int
    revision: Revision
    wire: bytes
    wire_sha256: str
    references: tuple
    released: tuple
    checksum: str


def compact(slot, generation, snapshot, wire, released):
    """Construct aliases from exactly the bytes checked against the ledger."""
    raw = unpack(wire, snapshot.history)
    require(digest(raw) == snapshot.revision.sha256, "ledger digest")
    aliases = tuple((name, len(raw), snapshot.revision.sha256) for name in ("history", "restore"))
    wire_hash = digest(wire)
    checksum = digest(encode([slot, generation, asdict(snapshot.revision), wire_hash,
                              aliases, released]))
    return Point(slot, generation, snapshot.revision, wire, wire_hash, aliases, released, checksum)


def restore(point, slot, prefix):
    """Check each alias, the compressed stream, and its full expanded prefix."""
    require(type(point) is Point and point.slot == slot and flow.revision_ok(point.revision)
            and type(point.generation) is int and point.generation >= 0
            and type(point.released) is tuple and point.generation == len(point.released),
            "checkpoint binding")
    snap = Snapshot(point.revision, prefix)
    require(point == compact(slot, point.generation, snap, point.wire, point.released),
            "checkpoint references")
    return snap


class BoundStore:
    """Synthetic shared state. Only a host-validated, settled import is eligible."""
    def __init__(self, conversation, speaker, prior, *, phase):
        require(phase in ("READY", "COMMITTED") and type(prior) is Snapshot
                and flow.revision_ok(prior.revision) and type(prior.history) is bytes
                and all(type(x) is str and x.strip() for x in (conversation, speaker)),
                "settled registered base required")
        self.binding = (conversation, speaker)
        self.slot = digest(encode([*self.binding, prior.revision.destination]))
        self.lease = Lock()
        self.ledger = prior
        self.wire = gzip.compress(prior.history, compresslevel=4, mtime=0)
        self.point = compact(self.slot, 0, prior, self.wire, ())
        self.uncertain = None

    def read_point(self):
        return deepcopy(self.point)

    def read_ledger(self):
        return deepcopy(self.ledger), self.wire

    def append(self, base, request, snapshot, wire):
        require(self.point == base and self.ledger.revision == base.revision
                and self.uncertain == request, "ledger CAS conflict")
        self.ledger, self.wire = snapshot, wire
        return snapshot.revision

    def release(self, base, point):
        require(self.point == base and point.generation == base.generation + 1
                and self.ledger.revision == point.revision
                and self.uncertain == ("release", point.released[-1][2]), "checkpoint CAS conflict")
        self.point = point
        self.uncertain = None
        return point.generation


class _Session(flow.Session):
    """Use the ordinary three-reviewer, generator receipt and pre-send gates."""
    def _record(self, turn):
        return dict(asdict(turn), reservation=self.intent)

    def _review_packet(self, reviews):
        require(all(type(r.finding) is str and r.finding.strip() for r in reviews),
                "empty review")
        # A lost generation receipt must not cause another render attempt.
        self.store.uncertain = ("generation", self.intent["request"])
        return super()._review_packet(reviews)

    def _sync(self, pool, state, turn, prior):
        if "revision" in state:
            return state["revision"]
        flow.check_base(prior, turn)
        raw = prior.history + encode(self._record(turn)) + b"\n"
        wire = gzip.compress(raw, compresslevel=4, mtime=0)
        rev = Revision(prior.revision.destination, prior.revision.version + 1,
                       digest(wire), digest(raw))
        expected = Snapshot(rev, raw)
        store, request = self.store, self.intent["request"]
        if self.current == prior:
            require(store.uncertain is None, "unresolved operation, query only")
            # Process-local fence only. No separate pending object is written.
            store.uncertain = request
            ack = store.append(self.base, request, expected, wire)
            require(flow.revision_ok(ack) and ack == rev, "unconfirmed ledger update")
        else:
            # Cold client after a lost ACK. The first read must already contain
            # the precise one-row advance, including the bound reservation.
            require(self.current == expected and self.current_wire == wire
                    and store.uncertain in (None, request), "different reservation")
        saved, fetched = store.read_ledger()
        require(flow.revision_ok(saved.revision) and saved == expected and fetched == wire,
                "ledger readback")
        unpack(fetched, raw)
        self.saved, self.fetched = saved, fetched
        self._pending[turn.idempotency_key] = state
        state["revision"] = rev
        return rev


class IntegratedResume:
    def __init__(self, store, host, reviewers):
        self.store, self.host, self.reviewers = store, host, reviewers

    def dispatch(self, turn):
        """Return a checked Answer once, None on replay, or Hold on ambiguity."""
        with self.store.lease:
            try:
                return self._dispatch(turn)
            except Hold:
                raise
            except Exception as exc:
                raise Hold("incomplete integrated resume") from exc

    def _dispatch(self, turn):
        store = self.store
        require(type(turn) is flow.Turn and (turn.conversation_id, turn.speaker) == store.binding,
                "different conversation or speaker")
        require(set(self.reviewers) == {"MELCHIOR", "BALTHASAR", "CASPER"}, "three roles")
        base = store.read_point()
        current, wire = store.read_ledger()
        require(flow.revision_ok(current.revision) and current.revision.sha256 == digest(current.history),
                "unbound ledger")
        size = base.references[0][1]
        require(type(size) is int and 0 <= size <= len(current.history), "invalid prefix")
        prior = restore(base, store.slot, current.history[:size])
        if current.revision == prior.revision:
            require(current == prior and wire == base.wire, "different ledger bytes")
        else:
            unpack(wire, current.history)
            require(current.revision.destination == prior.revision.destination
                    and current.revision.version == prior.revision.version + 1, "ledger conflict")
        request = digest(encode(asdict(turn)))
        for event, key, token, _, _ in base.released:
            if event == turn.turn_id or key == turn.idempotency_key:
                require(token == request and current == prior, "replay conflict")
                return None
        if base.released:
            previous = turn.previous
            require(type(previous) is flow.Supplement, "previous observation required")
            event, key, _, text, receipt = base.released[-1]
            require((previous.turn_id, previous.idempotency_key, previous.final, previous.receipt)
                    == (event, key, text, receipt), "previous answer or receipt changed")
        client = _Session(self.host, self.reviewers)
        client.store, client.base = store, base
        client.current, client.current_wire = current, wire
        client.intent = dict(slot=store.slot, generation=base.generation, checkpoint=base.checksum,
                             ledger=asdict(prior.revision), event=turn.turn_id,
                             request=request, sequence=turn.ledger_seq)
        try:
            answer = client.dispatch(turn, prior)
            record = (turn.turn_id, turn.idempotency_key, request, answer.text,
                      answer.generation_sha256)
            point = compact(store.slot, base.generation + 1, client.saved,
                            client.fetched, base.released + (record,))
            store.uncertain = ("release", request)
            ack = store.release(base, point)
            require(type(ack) is int and ack == point.generation, "unconfirmed release")
            fetched = store.read_point()
            require(fetched == point, "checkpoint readback")
            restore(fetched, store.slot, client.saved.history)
            return answer
        finally:
            client.close()
