"""The release must not silently enable a trial or misstate its evidence."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from peos_public_release import release_acceptance_errors


class CheckpointPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name)
        for part in ('admin', 'runtime', 'prompt'):
            shutil.copytree(ROOT / part, self.tree / part)

    def test_unbound_baseline_is_rejected(self):
        path = self.tree / 'admin/REV0.336_OWNER_ACCEPTANCE.json'
        data = json.loads(path.read_bytes())
        data['previous_public_archive_sha256'] = '0' * 64
        path.write_text(json.dumps(data))
        self.assertIn('OWNER_ACCEPTANCE_PREDECESSOR_DIFFERS', release_acceptance_errors(self.tree))

    def test_unsupported_claims_are_rejected_in_each_record(self):
        for relative in ('admin/REV0.336_STATUS.json', 'admin/PEOS_REV0.336_PUBLIC_METADATA.json'):
            path = self.tree / relative
            backup = path.read_bytes()
            for key, value in (('warm_reuse', 'ANY_CACHE'), ('lightweight_pending', 'UNBOUND'),
                               ('integrated_ticket', 'ENABLED'), ('completion_notification', 'ENABLED'),
                               ('initial_output_wait_ms', 1800), ('retry', 'RESEND'),
                               ('compact_ledger', 'UNCHECKED'), ('latency_target_met', True), ('latency_target_met', 0)):
                with self.subTest(file=relative, change=key, value=value):
                    data = json.loads(backup)
                    data['checkpoint_optimization'][key] = value
                    path.write_text(json.dumps(data))
                    self.assertIn('CHECKPOINT_POLICY_DIFFERS:' + relative,
                                  release_acceptance_errors(self.tree))
            path.write_bytes(backup)
