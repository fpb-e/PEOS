"""Synthetic evidence only. No live grants, responses or device connections."""
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
from peos_revision_policy import authority_value, specification_plan
from peos_session_policy import resolve_authority
from peos_assessment import CANON_ORDER, Coordinator, digest, Hold
from peos_attestation import verify_evidence, Policy


class CurrentAuthority(unittest.TestCase):
    def setUp(self):
        record = next((ROOT/'runtime').glob('PEOS_SESSION_RESTORE_rev*.json'))
        self.active = json.loads(record.read_text())['authority']
        self.legacy = dict(self.active, fallback_project='retired', fallback_authority='revoked')

    def test_restore_never_imports_retired_options(self):
        self.assertEqual(resolve_authority(self.legacy, self.legacy)['effective'], self.active)
        for field in ('fallback_project','fallback_authority'):
            self.assertNotIn(field, self.active)
            self.assertEqual(authority_value(dict(self.active, **{field:'retired'})), self.active)

    def test_retry_and_new_plan_use_current_schema(self):
        request = dict(action='SPECIFY', owner_authorized=True, request_id='example',
                       source_digest='a'*64)
        plan = specification_plan(self.legacy, **request)
        target = plan['target_authority'].copy()
        self.assertNotIn('fallback_project', target)
        plan['target_authority']['fallback_authority'] = 'retired'
        again = specification_plan(self.legacy, previous=plan, **request)
        self.assertEqual(again['target_authority'], target)

    def test_entry_points(self):
        paths = [ROOT/'REINJECT_FIRST.txt', ROOT/'PACKAGE_MANIFEST.txt',
                 *(ROOT/'prompt').glob('*.md'), *(ROOT/'runtime').glob('*.json'),
                 *(ROOT/'admin').glob('*'+self.active['current_canon'].upper()+'*json')]
        for path in paths:
            with self.subTest(path=path):
                self.assertNotRegex(path.read_text(), r'正本指示|上位正本|fallback_(?:authority|project)')


class ExternalChecks(unittest.TestCase):
    def setUp(self):
        self.policy = Policy('w','a','b','c','d','model','v','mode','profile','host')
        self.base = dict(sequence=4, journal_head='b'*64, external_sequence=4,
            external_head='b'*64, independent_store=True, atomic_check_and_consume=True,
            rollback_checked=True, live_authority=True, storage_receipt='example')
        self.run = dict(self.base, real_model=True, device_rehearsal=True,
            independent_review=True, effective_settings=True, media_checked=True,
            equivalence_checked=True, weights_pinned=True, input_order=list(CANON_ORDER),
            extra_inputs=[], weaker_retry=False, new_network_namespace=True, loopback_up=False,
            ipv4_routes=0, ipv6_usable_routes=0, relay='')

    def test_accepted_five_in_fixed_order(self):
        record=json.loads(next((ROOT/'admin').glob('*_OWNER_ACCEPTANCE.json')).read_bytes())
        pins = {Path(k).name:v for k,v in record['five_canon_sha256'].items()}
        c=Coordinator(':memory:',ROOT/'prompt',pins,{'old'},['example'])
        self.addCleanup(c.close)
        self.assertEqual(tuple(c.docs), CANON_ORDER)
        self.assertEqual({k:digest(v) for k,v in c.docs.items()}, pins)
        pins[CANON_ORDER[0]]='0'*64
        with self.assertRaises(Hold):
            Coordinator(':memory:',ROOT/'prompt',pins,{'old'},['example'])

    def test_rewind_or_missing_external_record(self):
        verify_evidence('grader', self.base, self.policy)
        for k,v in [('sequence',True),('external_sequence',3),('external_head','a'*64),
                    ('atomic_check_and_consume',False),('storage_receipt',''),
                    ('independent_store',False),('live_authority',False)]:
            with self.subTest(k=k),self.assertRaises(Hold):
                verify_evidence('grader', dict(self.base, **{k:v}), self.policy)

    def test_offline_never_falls_back(self):
        verify_evidence('preflight',self.run,self.policy)
        for k,v in [('ipv4_routes',1),('ipv6_usable_routes',1),('loopback_up',True),
                    ('extra_inputs',['extra']),('input_order',list(reversed(CANON_ORDER))),
                    ('weaker_retry',True),('real_model',False),('independent_review',False),
                    ('device_rehearsal',False),('equivalence_checked',False),('relay','remote')]:
            with self.subTest(k=k),self.assertRaises(Hold):
                verify_evidence('preflight',dict(self.run,**{k:v}),self.policy)

    def test_relay_requires_its_own_policy(self):
        policy = Policy(**{**vars(self.policy),'network':'RELAY_ONLY','relay':'test'})
        with self.assertRaises(Hold):
            verify_evidence('preflight',self.run,policy)
        verify_evidence('preflight',dict(self.run,relay_only=True,relay='test'),policy)

    def test_first_render_is_sealed_before_later_changes(self):
        frame = dict(self.base,actual_device=True,first_frame_sealed=True,
            first_render_sha256='c'*64,saved_sha256='c'*64,stream_log='s',
            first_frame_log='f',later_display_log='l',storage_readback='r')
        verify_evidence('display',frame,self.policy)
        for k,v in [('saved_sha256','d'*64),('first_frame_log',''),('actual_device',False)]:
            with self.subTest(k=k),self.assertRaises(Hold):
                verify_evidence('display',dict(frame,**{k:v}),self.policy)

