"""In-process transport and synthetic observations. No host service."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import gzip
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import peos_preprocess_flow as flow
from peos_preprocess_flow import (Hold, Review, Revision, Session, Snapshot,
                                  Supplement, Turn, WriteAck, digest, unpack)


class Adapter:
    def __init__(self, base):
        self.rev = base.revision
        self.events = []
        self.view = b"draft"
        self.check_ok = True
        self.ack = None
        self.after_write = lambda ack: ack
        self.transform = lambda payload: payload

    def head(self):
        self.events.append("head")
        return self.rev

    def update(self, previous, key, payload):
        self.events.append("update")
        if self.rev != previous:
            raise Hold("changed base")
        self.wire = payload
        self.raw = gzip.decompress(payload)
        self.rev = Revision(previous.destination, previous.version + 1,
                            "object-" + key, digest(self.raw))
        self.ack = WriteAck(self.rev, key, digest(payload), len(payload))
        return self.after_write(self.ack)

    def lookup(self, previous, key):
        self.events.append("lookup")
        return self.ack

    def fetch(self, confirmed, destination):
        self.events.append("fetch")
        with destination.open("xb") as f:
            f.write(self.transform(self.wire))
        return self.rev

    def context(self, turn):
        return self.view

    def accept(self, packet):
        self.events.append("accept")
        self.packet = packet
        return digest(packet)

    def clock(self):
        self.events.append("clock")
        return datetime(2020, 5, 1, 16, 30, 4, 500, tzinfo=timezone.utc)

    def render(self, packet, header):
        self.events.append("render")
        return "Example"

    def check(self, answer, packet):
        self.events.append("check")
        self.checked = answer
        return self.check_ok and self.packet == packet


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.data = b"example"
        self.wire = gzip.compress(self.data, compresslevel=4, mtime=0)

    def test_single_stream(self):
        self.assertEqual(unpack(self.wire, self.data), self.data)

    def test_checksum(self):
        damaged = bytearray(self.wire)
        damaged[-8] ^= 1
        with self.assertRaises(Hold):
            unpack(bytes(damaged), self.data)

    def test_truncated_stream(self):
        with self.assertRaises(Hold):
            unpack(self.wire[:-1], self.data)

    def test_additional_member(self):
        with self.assertRaises(Hold):
            unpack(self.wire + gzip.compress(b""), self.data)

    def test_trailing_byte(self):
        with self.assertRaises(Hold):
            unpack(self.wire + b"\0", self.data)

    def test_unexpected_content_or_length(self):
        for value in (b"example!", b"Example", b"", b"ex"):
            with self.subTest(expected=value), self.assertRaises(Hold):
                unpack(self.wire, value)


class FlowTests(unittest.TestCase):
    def setUp(self):
        history = b'{ "format" : "before" }\r\n'
        self.base = Snapshot(Revision("local", 0, "first", digest(history)), history)
        self.turn = Turn("room", "member", 1, "a", "op-a", "ok",
                         "2020-05-01T15:00:00+00:00")
        self.host = Adapter(self.base)
        reviewers = {name: self.reviewer(name) for name in ("one", "two", "three")}
        self.session = Session(self.host, reviewers)
        self.addCleanup(self.session.close)

    def reviewer(self, name, barrier=None):
        def review(raw):
            if barrier:
                barrier.wait(timeout=5)
            self.host.events.append(name)
            return Review(name, digest(raw), True)
        return review

    def dispatch(self):
        return self.session.dispatch(self.turn, self.base)

    def hold(self):
        with self.assertRaises(Hold):
            self.dispatch()
        self.assertNotIn("clock", self.host.events)
        self.assertNotIn("render", self.host.events)

    def advance(self, previous=None):
        self.base = Snapshot(self.host.rev, self.host.raw)
        self.turn = replace(self.turn, turn_id="b", ledger_seq=2,
                            idempotency_key="op-b", previous=previous)

    def test_all_roles_overlap_sync(self):
        barrier = Barrier(4)
        for role in self.session.reviewers:
            self.session.reviewers[role] = self.reviewer(role, barrier)
        self.host.head = lambda: (barrier.wait(timeout=5), self.host.rev)[1]
        result = self.dispatch()
        self.assertEqual(self.host.events[-4:], ["accept", "clock", "render", "check"])
        self.assertEqual(result.text, self.host.checked)
        self.assertTrue(result.text.startswith("**2020-05-02 01:30:04 JST**\n\n"))
        self.assertEqual(len(result.reviews), 3)
        self.assertEqual(result.generation_sha256, digest(self.host.packet))

    def test_history_bytes_retained(self):
        result = self.dispatch()
        self.assertTrue(self.host.raw.startswith(self.base.history))
        self.assertEqual(result.history_sha256, digest(self.host.raw))
        self.assertEqual(len(self.host.raw.splitlines()), 2)

    def test_short_and_long_ordinary_turns(self):
        for index, text in enumerate(("!", "hello", "save this", "word " * 500), 1):
            self.turn = replace(self.turn, text=text, turn_id=str(index),
                                idempotency_key="k" + str(index), ledger_seq=index)
            self.assertEqual(len(self.dispatch().reviews), 3)
            self.base = Snapshot(self.host.rev, self.host.raw)

    def test_context_changed_during_sync(self):
        def switch(ack):
            self.host.view = b"revised"
            return ack
        self.host.after_write = switch
        self.dispatch()
        for role in self.session.reviewers:
            self.assertEqual(self.host.events.count(role), 2)
        self.assertEqual(self.host.events.count("update"), 1)
        self.assertIn(b"revised".hex().encode(), self.host.packet)

    def test_continual_changes(self):
        values = iter((b"A", b"B", b"C", b"D"))
        self.host.context = lambda turn: next(values)
        self.hold()
        self.assertNotIn("accept", self.host.events)

    def test_missing_role(self):
        del self.session.reviewers["one"]
        self.hold()
        self.assertNotIn("update", self.host.events)

    def test_wrong_role(self):
        self.session.reviewers["one"] = self.reviewer("two")
        self.hold()
        self.assertNotIn("accept", self.host.events)

    def test_stale_approval(self):
        self.session.reviewers["three"] = lambda raw: Review("three", digest(b""), True)
        self.hold()

    def test_review_failure_recheck_without_write(self):
        self.session.reviewers["three"] = lambda raw: Review("three", digest(raw), False)
        self.hold()
        self.session.reviewers["three"] = self.reviewer("three")
        self.dispatch()
        self.assertEqual(self.host.events.count("update"), 1)

    def test_changed_prefix(self):
        self.base = replace(self.base, history=b'{}\n')
        self.hold()
        self.assertNotIn("update", self.host.events)

    def test_changed_destination(self):
        self.host.rev = replace(self.host.rev, destination="different")
        self.hold()
        self.assertNotIn("update", self.host.events)

    def test_distinguish_bool_and_integer_version(self):
        self.host.rev = replace(self.host.rev, version=False)
        self.hold()

    def test_no_send_when_setup_fails(self):
        with patch.object(flow, "TemporaryDirectory", side_effect=OSError):
            self.hold()
        self.assertNotIn("update", self.host.events)

    def test_dirty_slot(self):
        def add_file(ack):
            temp = self.session._pending[self.turn.idempotency_key]["work"]
            (Path(temp.name) / "inbox" / "other").touch()
            return ack
        self.host.after_write = add_file
        self.hold()
        self.assertNotIn("fetch", self.host.events)

    def test_directory_replaced(self):
        def switch(ack):
            slot = Path(self.session._pending[self.turn.idempotency_key]["work"].name) / "inbox"
            slot.rmdir()
            slot.mkdir(mode=0o700)
            return ack
        self.host.after_write = switch
        self.hold()
        self.assertNotIn("fetch", self.host.events)

    def test_missing_ack_only_lookup(self):
        self.host.after_write = lambda ack: None
        self.hold()
        self.assertNotIn("fetch", self.host.events)
        self.dispatch()
        self.assertEqual(self.host.events.count("update"), 1)
        self.assertEqual(self.host.events.count("lookup"), 1)

    def test_unknown_update_after_exception(self):
        def lost(ack):
            raise TimeoutError
        self.host.after_write = lost
        self.hold()
        self.host.ack = None
        self.hold()
        self.assertEqual(self.host.events.count("update"), 1)

    def test_resume_rechecks_permissions(self):
        self.host.after_write = lambda ack: None
        self.hold()
        temp = self.session._pending[self.turn.idempotency_key]["work"]
        (Path(temp.name) / "inbox").chmod(0o755)
        self.hold()
        self.assertNotIn("fetch", self.host.events)

    def test_mismatched_ack_key(self):
        self.host.after_write = lambda ack: replace(ack, key="different")
        self.hold()
        self.assertNotIn("fetch", self.host.events)

    def test_unexpected_revision(self):
        self.host.after_write = lambda ack: replace(
            ack, revision=replace(ack.revision, version=8))
        self.hold()

    def test_wrong_readback_metadata(self):
        fetch = self.host.fetch
        self.host.fetch = lambda r, p: replace(fetch(r, p), object_id="other")
        self.hold()

    def test_wire_bytes_differ_despite_equal_plaintext(self):
        self.host.transform = lambda wire: gzip.compress(gzip.decompress(wire), mtime=1)
        self.hold()

    def test_generator_receipt_required(self):
        self.host.accept = lambda data: digest(b"other")
        self.hold()
        self.hold()

    def test_clock_must_follow_observation(self):
        self.host.clock = lambda: datetime(2019, 1, 1, tzinfo=timezone.utc)
        self.hold()

    def test_body_retry_uses_first_clock(self):
        self.host.check_ok = False
        with self.assertRaises(Hold):
            self.dispatch()
        self.host.check_ok = True
        self.assertEqual(self.dispatch().text, self.host.checked)
        for event in ("clock", "accept", "update"):
            self.assertEqual(self.host.events.count(event), 1)

    def test_replay_same_request(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: self.dispatch(), range(4)))
        self.assertTrue(all(x is replies[0] for x in replies))
        self.assertEqual(self.host.events.count("update"), 1)

    def test_conflicting_replay(self):
        self.dispatch()
        self.turn = replace(self.turn, text="unexpected")
        with self.assertRaises(Hold):
            self.dispatch()

    def test_supplement_same_conversation(self):
        answer = self.dispatch()
        self.advance(Supplement("room", 1, "a", "op-a", answer.text, answer.generation_sha256))
        self.dispatch()
        self.assertEqual(self.host.events.count("update"), 2)

    def test_supplement_other_conversation(self):
        answer = self.dispatch()
        self.advance(Supplement("other", 1, "a", "op-a", answer.text, answer.generation_sha256))
        with self.assertRaises(Hold):
            self.dispatch()
        self.assertEqual(self.host.events.count("update"), 1)

    def test_supplement_only_once(self):
        answer = self.dispatch()
        self.advance(Supplement("room", 1, "a", "op-a", answer.text, answer.generation_sha256))
        self.dispatch()
        self.base = Snapshot(self.host.rev, self.host.raw)
        self.turn = replace(self.turn, ledger_seq=3, turn_id="c", idempotency_key="op-c")
        with self.assertRaises(Hold):
            self.dispatch()
        self.assertEqual(self.host.events.count("update"), 2)

    def interleave(self):
        answer_a = self.dispatch()
        self.advance()
        self.turn = replace(self.turn, conversation_id="side")
        answer_b = self.dispatch()
        self.base = Snapshot(self.host.rev, self.host.raw)
        self.turn = replace(self.turn, conversation_id="room", ledger_seq=3,
                            turn_id="c", idempotency_key="op-c")
        return answer_a, answer_b

    def test_late_supplement_skips_other_room(self):
        first, second = self.interleave()
        self.turn = replace(self.turn, previous=Supplement(
            "room", 1, "a", "op-a", first.text, first.generation_sha256))
        self.dispatch()
        self.assertIn(first.generation_sha256.encode(), self.host.raw)
        self.assertNotIn(second.generation_sha256.encode(), self.host.raw)

    def test_interleaved_sources_never_close_another_room(self):
        first, second = self.interleave()
        for sequence, turn, key, evidence in [
                (2, "b", "op-b", second), (1, "a", "op-b", second),
                (1, "a", "op-a", second), (True, "a", "op-a", first)]:
            self.turn = replace(self.turn, previous=Supplement(
                "room", sequence, turn, key, evidence.text, evidence.generation_sha256))
            with self.subTest(key=key, sequence=sequence), self.assertRaises(Hold):
                self.dispatch()
        self.assertEqual(self.host.events.count("update"), 2)

    def test_wrong_speaker_and_mistyped_sequence(self):
        first = self.dispatch()
        self.advance(Supplement("room", 1, "a", "op-a", first.text, first.generation_sha256))
        for speaker, number in [("other", 2), ("member", "2"), ("member", 3)]:
            self.turn = replace(self.turn, speaker=speaker, ledger_seq=number)
            with self.subTest(speaker=speaker, number=number), self.assertRaises(Hold):
                self.dispatch()
        self.assertEqual(self.host.events.count("update"), 1)
