"""In-process storage faults only. No account, network or model required."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from peos_integrated_resume import BoundStore, IntegratedResume, restore
from peos_preprocess_flow import Hold, Review, Revision, Snapshot, Supplement, Turn, digest


class Host:
    def __init__(self):
        self.renders = 0
        self.sent = []

    def confirm_previous(self, previous, prior):
        return True  # Simulated independent observation.

    def context(self, turn):
        return b"synthetic"

    def accept(self, packet):
        self.sent.append(packet)
        return digest(packet)

    def clock(self):
        return datetime(2020, 1, 2, tzinfo=timezone.utc)

    def render(self, packet, header):
        self.renders += 1
        return "example"

    def check(self, answer, packet):
        return packet == self.sent[-1]


class IntegratedTests(unittest.TestCase):
    def setUp(self):
        history = b'{ "ledger_seq": 5, "schema": "legacy" }\r\n'
        self.old = Snapshot(Revision("store", 12, "old", digest(history)), history)
        self.turn = Turn("room", "reader", 6, "event", "key", "Example", "2020-01-01T00:00:00Z")
        self.store = BoundStore("room", "reader", self.old, phase="COMMITTED")
        self.host = Host()
        self.reviews = {role: lambda data, name=role: Review(name, digest(data), True, "checked")
                        for role in ("MELCHIOR", "BALTHASAR", "CASPER")}

    def send(self, turn=None):
        # A fresh client must never rely on an earlier client's answer cache.
        return IntegratedResume(self.store, self.host, self.reviews).dispatch(turn or self.turn)

    def test_single_cas_and_independent_reads(self):
        s = self.store
        with patch.object(s, "append", wraps=s.append) as put, \
             patch.object(s, "read_ledger", wraps=s.read_ledger) as data, \
             patch.object(s, "read_point", wraps=s.read_point) as points:
            answer = self.send()
        self.assertEqual((put.call_count, data.call_count, points.call_count), (1, 2, 2))
        self.assertEqual(len(answer.reviews), 3)
        self.assertEqual(s.point.wire, s.wire)
        self.assertTrue(s.ledger.history.startswith(self.old.history))
        row = json.loads(gzip.decompress(s.point.wire).splitlines()[-1])
        self.assertEqual(row["reservation"]["ledger"]["version"], 12)
        self.assertEqual(row["reservation"]["sequence"], 6)
        self.assertEqual(row["text"], self.turn.text)
        self.assertEqual(json.loads(self.host.sent[0])["request"]["turn"], row)

    def test_unsettled_legacy_import_holds(self):
        with self.assertRaises(Hold):
            BoundStore("room", "reader", self.old, phase="PENDING")

    def test_two_clients_same_request(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(self.send, [self.turn] * 2))
        self.assertEqual(answers.count(None), 1)
        self.assertEqual((self.host.renders, self.store.ledger.revision.version), (1, 13))

    def test_different_event_same_text_and_reverse_replay(self):
        answer = self.send()
        prev = Supplement("room", 6, "event", "key", answer.text, answer.generation_sha256)
        following = replace(self.turn, ledger_seq=7, turn_id="other", idempotency_key="key2",
                            previous=prev)
        with self.assertRaises(Hold):
            self.send(replace(following, previous=None))
        with self.assertRaises(Hold):
            self.send(replace(following, previous=replace(prev, final="substitution")))
        self.send(following)
        self.assertIsNone(self.send())
        self.assertEqual((self.host.renders, self.store.point.generation), (2, 2))

    def test_changed_request_holds(self):
        self.send()
        for delta in (dict(text="Example "), dict(conversation_id="another"),
                      dict(speaker="other"), dict(turn_id="new"), dict(idempotency_key="key2")):
            with self.subTest(delta=delta), self.assertRaises(Hold):
                self.send(replace(self.turn, **delta))
        self.assertEqual(self.host.renders, 1)

    def test_lost_update_or_interrupted_client(self):
        s = self.store
        real = s.append

        def save_and_stop(*args):
            real(*args)
            raise TimeoutError

        with patch.object(s, "append", side_effect=save_and_stop) as put:
            with self.assertRaises(Hold):
                self.send()
            with self.assertRaises(Hold):
                self.send(replace(self.turn, text="changed"))
            s.uncertain = None  # discard transient client state
            with patch.object(s, "read_ledger", wraps=s.read_ledger) as read:
                self.assertIsNotNone(self.send())
            self.assertEqual((read.call_count, put.call_count), (2, 1))
        self.assertEqual(self.host.renders, 1)
        self.assertEqual(s.point.generation, 1)

    def test_unknown_without_visible_append_never_resends(self):
        with patch.object(self.store, "append", side_effect=TimeoutError) as put:
            for _ in range(2):
                with self.assertRaises(Hold):
                    self.send()
            self.assertEqual(put.call_count, 1)

    def test_lost_checkpoint_ack_is_not_delivery(self):
        real = self.store.release

        def lose(*args):
            real(*args)
            raise TimeoutError

        with patch.object(self.store, "release", side_effect=lose), self.assertRaises(Hold):
            self.send()
        self.assertIsNone(self.send())
        self.assertEqual(self.host.renders, 1)

    def test_unknown_checkpoint_does_not_regenerate(self):
        with patch.object(self.store, "release", side_effect=TimeoutError):
            for _ in range(2):
                with self.assertRaises(Hold):
                    self.send()
            self.assertEqual(self.host.renders, 1)

    def test_version_changed_at_cas(self):
        real = self.store.append

        def race(*args):
            self.store.ledger = replace(self.old, revision=replace(self.old.revision, version=15))
            return real(*args)

        with patch.object(self.store, "append", side_effect=race), self.assertRaises(Hold):
            self.send()
        self.assertEqual(self.store.ledger.history, self.old.history)
        self.assertEqual(self.host.renders, 0)

    def test_bad_ledger_readback_blocks_generation(self):
        old = self.store.read_ledger()
        with patch.object(self.store, "read_ledger", side_effect=[old, old]), self.assertRaises(Hold):
            self.send()
        self.assertEqual(self.host.sent, [])
        self.assertEqual(self.store.point.generation, 0)

    def test_bad_checkpoint_readback_blocks_return(self):
        old = self.store.point
        with patch.object(self.store, "read_point", side_effect=[old, old]), self.assertRaises(Hold):
            self.send()
        self.assertIsNone(self.send())
        self.assertEqual(self.host.renders, 1)

    def test_checkpoint_alias_and_member_tampering(self):
        self.send()
        p, raw = self.store.point, self.store.ledger.history
        for wrong in (replace(p, references=p.references[:-1]), replace(p, slot="other"),
                      replace(p, references=p.references[::-1]), replace(p, wire=p.wire[:-1]),
                      replace(p, wire=p.wire + gzip.compress(b"")), replace(p, wire_sha256="0"*64),
                      replace(p, released=(("bad",),))):
            with self.subTest(checksum=wrong.wire_sha256), self.assertRaises(Hold):
                restore(wrong, self.store.slot, raw)
        with self.assertRaises(Hold):
            restore(p, self.store.slot, raw.replace(b"Example", b"example"))

    def test_review_receipt_and_pre_send_gates(self):
        with patch.dict(self.reviews, CASPER=lambda raw: Review("CASPER", digest(raw), True, "")):
            with self.assertRaises(Hold):
                self.send()
        self.assertEqual(self.host.sent, [])
        with patch.object(self.host, "accept", return_value="invalid") as accept:
            for _ in range(2):
                with self.assertRaises(Hold):
                    self.send()
            self.assertEqual(accept.call_count, 1)
        self.assertEqual(self.host.renders, 0)
        self.assertEqual(self.store.ledger.revision.version, 13)
        self.assertEqual(self.store.point.generation, 0)
        self.store = BoundStore("room", "reader", self.old, phase="READY")
        with patch.object(self.host, "check", return_value=False):
            for _ in range(2):
                with self.assertRaises(Hold):
                    self.send()
        self.assertEqual(self.host.renders, 1)
        self.assertEqual(self.store.point.generation, 0)


if __name__ == "__main__":
    unittest.main()
