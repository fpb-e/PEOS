"""Offline host adapter with synthetic bytes. No external service or real accounts."""
from dataclasses import replace
import gzip
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from peos_new_tab import ROLES, open_new_tab
from peos_preprocess_flow import (Hold, Review, Revision, Snapshot, Supplement,
                                  digest, encode)
from test_preprocess_flow import Adapter


OBSERVED = "2020-05-01T16:00:00+00:00"


class SyntheticHost(Adapter):
    def __init__(self, base):
        super().__init__(base)
        self.raw = base.history
        self.wire = gzip.compress(self.raw, mtime=0)
        self.allowed = True
        self.pending = False
        self.visible = None
        self.confirmed = set()
        self.downloads = []

    def authorize_tab(self, speaker, destination, mode):
        return self.allowed and (speaker, destination, mode) == ("sample", "demo", "FULL")

    def pending_write(self, speaker, destination):
        return self.pending

    def fetch(self, confirmed, destination):
        self.downloads.append(destination)
        return super().fetch(confirmed, destination)

    def confirm_previous(self, previous, prior):
        if previous == self.visible and prior.history == self.raw and prior.revision == self.rev:
            self.confirmed.add((previous, prior.revision))
        return ((previous, prior.revision) in self.confirmed
                and digest(prior.history) == prior.revision.sha256)


class NewTabTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.prefix = (b'{ "legacy": true }\r\n'
                       b'{"ledger_seq":6,"conversation_id":"past","speaker":"sample",'
                       b'"turn_id":"older","idempotency_key":"older-key"}\n')
        self.floor = Snapshot(Revision("demo", 2, "old", digest(self.prefix)), self.prefix)
        self.host = SyntheticHost(self.floor)
        self.reviews = {role: self.review(role) for role in ROLES}

    @staticmethod
    def review(role):
        return lambda raw: Review(role, digest(raw), True, "Synthetic check by " + role)

    def start(self, name="tab", **changes):
        args = dict(floor=self.floor, workspace=self.root / name, speaker="sample", new_tab=True)
        args.update(changes)
        tab = open_new_tab(self.host, self.reviews, **args)
        self.addCleanup(tab.close)
        return tab

    def first(self, tab):
        return tab.dispatch("alpha", "key-a", "Hi", OBSERVED)

    def prior(self, tab, result):
        return Supplement(tab.conversation_id, 7, "alpha", "key-a", result.text,
                          result.generation_sha256)

    def follow(self, tab, previous):
        return tab.dispatch("beta", "key-b", "Keep this", OBSERVED, previous=previous)

    def test_read_only_start_first_ordinary_and_confirmed_next(self):
        tab = self.start()
        self.assertEqual(self.host.events, ["head", "fetch", "fetch", "head"])
        self.assertEqual(len(set(self.host.downloads)), 2)
        self.assertNotEqual(tab.conversation_id, "past")
        self.assertEqual(tab.next_seq, 7)
        reserve = self.root / "tab/7.reserved.json"
        update = self.host.update
        def check_reservation(base, key, wire):
            local = json.loads(reserve.read_bytes())
            self.assertEqual(local["wire_sha256"], digest(wire))
            self.assertEqual(local["row"], json.loads(gzip.decompress(wire).splitlines()[-1]))
            return update(base, key, wire)
        with patch.object(self.host, "update", side_effect=check_reservation):
            answer = self.first(tab)
        raw = self.host.raw
        self.assertTrue(raw.startswith(self.prefix))
        self.assertEqual(raw[len(self.prefix):].count(b"\n"), 1)
        row = json.loads(raw.splitlines()[-1])
        self.assertEqual(row["ledger_seq"], 7)
        self.assertEqual(row["conversation_id"], tab.conversation_id)
        self.assertEqual(row["previous_receipt_status"], "NEW_CONVERSATION")
        for key in ("previous", "previous_assistant_final", "previous_preprocessing_receipt"):
            self.assertIsNone(row[key])
        self.assertEqual(answer.history_sha256, digest(raw))
        packet = json.loads(self.host.packet)
        self.assertEqual(packet["request"]["turn"], row)
        self.assertEqual({r["role"] for r in packet["reviews"]}, ROLES)
        self.assertEqual(packet["reviews_sha256"], digest(encode(packet["reviews"])))
        self.assertEqual(answer.generation_sha256, digest(self.host.packet))
        self.assertEqual(self.host.events[-4:], ["accept", "clock", "render", "check"])
        self.assertIs(self.first(tab), answer)
        self.assertEqual(self.host.events.count("update"), 1)
        self.host.visible = self.prior(tab, answer)
        self.follow(tab, self.host.visible)
        self.assertTrue(self.host.raw.startswith(raw))
        bound = json.loads(self.host.raw.splitlines()[-1])
        self.assertEqual(bound["ledger_seq"], 8)
        self.assertEqual(bound["previous_receipt_status"], "BOUND")
        self.assertEqual(bound["previous"]["idempotency_key"], "key-a")
        self.assertEqual(bound["previous_assistant_final"], answer.text)
        self.assertEqual(bound["previous_preprocessing_receipt"], answer.generation_sha256)
        self.assertEqual(self.host.events.count("update"), 2)

    def test_explicit_new_tab_and_authorized_fresh_workspace_required(self):
        for kw in (dict(new_tab=False), dict(new_tab=1), dict(speaker="foreign"),
                   dict(floor=replace(self.floor, history=b"{}\n"))):
            with self.subTest(kwargs=kw), self.assertRaises(Hold):
                self.start(**kw)
        self.host.pending = True
        with self.assertRaises(Hold):
            self.start()
        self.host.pending = False
        self.start()
        with self.assertRaises(Hold):
            self.start()
        self.assertNotIn("update", self.host.events)

    def test_stale_foreign_or_replaced_revision(self):
        for i, change in enumerate((dict(version=1), dict(version=True), dict(destination="elsewhere"),
                                    dict(object_id="swapped"), dict(version=3))):
            self.host.rev = replace(self.floor.revision, **change)
            with self.subTest(change=change), self.assertRaises(Hold):
                self.start(str(i))
        self.assertNotIn("update", self.host.events)

    def test_separate_downloads_must_agree_in_both_forms(self):
        for i, wire in enumerate((gzip.compress(self.prefix, mtime=1), self.host.wire[:-1],
                                  self.host.wire + gzip.compress(b""), gzip.compress(b"{}\n"))):
            copies = iter((self.host.wire, wire))
            self.host.transform = lambda _: next(copies)
            with self.subTest(i=i), self.assertRaises(Hold):
                self.start(str(i))
        self.assertNotIn("update", self.host.events)

    def test_preserve_plain_input_and_bound_expansion(self):
        with self.assertRaises(Hold):
            self.start("small", max_bytes=len(self.prefix)-1)
        self.host.wire = self.prefix
        self.first(self.start())
        self.assertTrue(gzip.decompress(self.host.wire).startswith(self.prefix))

    def test_moved_copy_replaced_download_and_revocation_hold(self):
        fetch = self.host.fetch
        for change in ("moved", "replaced", "revoked"):
            self.host.allowed = True
            def changed(revision, target):
                if target.name == "first":
                    return fetch(revision, target)
                first = target.with_name("first")
                if change == "moved":
                    first.rename(target)
                    first.write_bytes(self.host.wire)
                    return revision
                if change == "replaced":
                    first.rename(first.with_name("away"))
                    first.write_bytes(self.host.wire)
                else:
                    self.host.allowed = False
                return fetch(revision, target)
            self.host.fetch = changed
            with self.subTest(change=change), self.assertRaises(Hold):
                self.start(change)
            self.assertFalse((self.root / change / "anchor.json").exists())
        self.assertNotIn("update", self.host.events)

    def test_no_foreign_prior_duplicate_id_or_invented_confirmation(self):
        tab = self.start()
        foreign = Supplement("past", 6, "older", "older-key", "example", "receipt")
        with self.assertRaises(Hold):
            self.follow(tab, foreign)
        for tid, key in (("older", "key-a"), ("alpha", "older-key")):
            with self.assertRaises(Hold):
                tab.dispatch(tid, key, "Hello", OBSERVED)
        self.assertNotIn("update", self.host.events)
        visible = self.prior(tab, self.first(tab))
        with self.assertRaises(Hold):
            self.follow(tab, visible)
        self.host.visible = visible
        for prior in (None, foreign, replace(visible, receipt="different"),
                      replace(visible, final="other"), replace(visible, turn_id="other"),
                      replace(visible, idempotency_key="other"), replace(visible, ledger_seq=7.0)):
            with self.subTest(prior=prior), self.assertRaises(Hold):
                self.follow(tab, prior)
        self.assertEqual(self.host.events.count("update"), 1)

    def test_newer_verified_suffix_and_old_tab_hold(self):
        original = self.start()
        self.host.visible = self.prior(original, self.first(original))
        self.follow(original, self.host.visible)
        second = self.start("second")
        self.assertNotEqual(original.conversation_id, second.conversation_id)
        self.assertEqual(second.next_seq, 9)
        stale = self.start("stale")
        second.dispatch("gamma", "key-c", "?", OBSERVED)
        self.assertEqual(json.loads(self.host.raw.splitlines()[-1])["previous_receipt_status"],
                         "NEW_CONVERSATION")
        with self.assertRaises(Hold):
            stale.dispatch("delta", "key-d", "!", OBSERVED)
        self.assertEqual(self.host.events.count("update"), 3)

    def test_reject_changed_prefix_gaps_supplements_and_ambiguous_fields(self):
        self.first(self.start())
        first = json.loads(self.host.raw.splitlines()[-1])
        def append(**changes):
            return self.prefix + encode(dict(first, **changes)) + b"\n"
        for i, data in enumerate((self.host.raw.replace(b"true", b"false"), self.prefix,
                                  append(ledger_seq=8), append(previous_assistant_final="foreign"),
                                  append(assistant_final_supplements=[]),
                                  append(preprocessing_receipt_supplements=[]),
                                  append(conversation_id="past"), append(idempotency_key="older-key"),
                                  append().replace(b'"ledger_seq":7', b'"ledger_seq":7,"ledger_seq":7'))):
            self.host.wire = gzip.compress(data)
            self.host.rev = replace(self.host.rev, sha256=digest(data))
            with self.subTest(i=i), self.assertRaises(Hold):
                self.start(str(i))
        self.assertEqual(self.host.events.count("update"), 1)

    def test_historical_pair_needs_independent_evidence_for_exact_revision(self):
        tab = self.start()
        self.host.visible = self.prior(tab, self.first(tab))
        prefix = self.host.raw
        self.follow(tab, self.host.visible)
        row = json.loads(self.host.raw.splitlines()[-1])
        for n, edits in enumerate((
                dict(previous_assistant_final="different"),
                dict(previous_preprocessing_receipt="a" * 64),
                dict(base_revision=dict(row["base_revision"], object_id="replacement")),
                dict(base_revision=dict(row["base_revision"], sha256="0" * 64)),
                {})):
            if not edits:
                self.host.confirmed.clear()
            data = prefix + encode(dict(row, **edits)) + b"\n"
            self.host.rev = replace(self.host.rev, sha256=digest(data))
            self.host.wire = gzip.compress(data)
            with self.subTest(i=n), self.assertRaises(Hold):
                self.start(str(n))
        self.assertEqual(self.host.events.count("update"), 2)

    def test_unresolved_write_after_preparation_blocks_reservation(self):
        tab = self.start()
        self.host.pending = True
        with self.assertRaises(Hold):
            self.first(tab)
        self.assertFalse((self.root / "tab/7.reserved.json").exists())
        self.assertNotIn("update", self.host.events)
        self.host.pending = False
        self.first(tab)
        self.assertEqual(self.host.events.count("update"), 1)

    def test_unresolved_write_allows_only_identical_lookup(self):
        tab = self.start()
        self.host.after_write = lambda _: None
        with self.assertRaises(Hold):
            self.first(tab)
        with self.assertRaises(Hold):
            tab.dispatch("other", "other-key", "Hi", OBSERVED)
        with self.assertRaises(Hold):
            tab.dispatch("alpha", "key-a", "changed", OBSERVED)
        self.first(tab)
        self.assertEqual(self.host.events.count("update"), 1)
        self.assertEqual(self.host.events.count("lookup"), 1)

    def test_bad_readback_or_input_receipt_does_not_resubmit(self):
        tab = self.start()
        self.host.transform = lambda wire: wire + b"!"
        for _ in range(2):
            with self.assertRaises(Hold):
                self.first(tab)
        self.assertNotIn("accept", self.host.events)
        self.assertEqual(self.host.events.count("update"), 1)

    def test_generator_receipt_mismatch_stops_before_clock(self):
        tab = self.start()
        self.host.accept = lambda packet: digest(b"unrelated packet")
        for _ in range(2):
            with self.assertRaises(Hold):
                self.first(tab)
        self.assertNotIn("clock", self.host.events)
        self.assertEqual(self.host.events.count("update"), 1)

    def test_access_roles_and_findings_are_required(self):
        tab = self.start()
        self.host.allowed = False
        with self.assertRaises(Hold):
            self.first(tab)
        self.host.allowed = True
        del tab.reviewers["CASPER"]
        with self.assertRaises(Hold):
            self.first(tab)
        self.assertNotIn("update", self.host.events)
        tab.reviewers["CASPER"] = lambda raw: Review("CASPER", digest(raw), True)
        with self.assertRaises(Hold):
            self.first(tab)
        self.assertNotIn("accept", self.host.events)
        tab.reviewers["CASPER"] = self.review("CASPER")
        self.first(tab)
        self.assertEqual(self.host.events.count("update"), 1)
