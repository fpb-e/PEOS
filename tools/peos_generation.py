"""Prepare an explicit, scope-limited request for a host generator.

No authentication, language model, or semantic grader is provided here.
The host supplies the current utterance separately from quotes/attachments.
"""
from copy import deepcopy
from pathlib import Path
from peos_request import classify, resolve
from peos_delivery import first_line

import peos_clock_receipt as timing
from peos_division_core import load_profile, surface_violations
from peos_next_spec_validation import rule_blocks
from peos_response_policy import ANALYTIC_TASKS, ROLES, response_plan
from peos_scoped_ledger import digest

COMMON = (
    'RUNTIME.CORRECTION.SUMMARY_COMPRESSION_GUARD', 'RUNTIME.OUTPUT.PRECOMMIT_AUDIT_REQUIRED',
    'SPEC.EVIDENCE.SOURCE_STATUS_MATRIX', 'SPEC.EVIDENCE.SOURCE_SEPARATION',
    'SPEC.RESTORE.GLOBAL_PEOS_RESPONSE_CORE', 'SPEC.DEBATE.FAIRNESS_AND_SELF_CORRECTION',
    'SPEC.HUMOR.CONTEXTUAL', 'SPEC.CORRECTION.USER_OVERRIDE',
    'SPEC.LEARNING.FATHER_STYLE_STRUCTURE', 'SPEC.STYLE.RESPONSE_DENSITY_HARD_GATE',
    'SPEC.REV315.CORE_002', 'SPEC.REV316.REL_001',
    'SPEC.QUOTE.SPEAKER_CONTEXT_SEPARATION', 'SPEC.OPSEC.MINIMUM_NECESSARY_DISCLOSURE',
    'PHILOSOPHY.MAGI', 'PHILOSOPHY.PROVENANCE_BEFORE_ASSERTION',
    'RUNTIME.MAGI.DELTA_ONLY', 'RUNTIME.PREPROCESS.PRE_FINAL_BARRIER',
    'RUNTIME.RESTORE.THIN_ADAPTER_GATE', 'DESIGN.HISTORY.MANAGEMENT_ASSET',
    'DESIGN.RESTORE.GLOBAL_CORE_THIN_ADAPTER', 'FIXTURE.STYLE.RESTORE_A_TO_J')
FIELDS = {'role', 'basis', 'effect', 'request'}
CHECKS = {'judgment', 'correction', 'speaker', 'disclosure', 'evidence', 'brevity'}


def canon_input(root, role, full):
    profile = load_profile(root)
    blocks = rule_blocks(root)
    names = COMMON + ('SPEC.COORDINATE.'+role,)
    if role == 'MOTHER':
        names += ('SPEC.OUTPUT.MOTHER_STANDARD_JAPANESE',)
    sources = profile['source_canon_sha256']
    rules = {}
    for key in names:
        owner, block = blocks[key]
        path = 'prompt/PEOS_CURRENT_'+owner+'_JP.md'
        if path not in sources or '- REQUIREMENT: ' not in block:
            raise ValueError('unbound canonical rule')
        rules[key] = dict(path=path, sha256=digest(block.encode()), text=block)
    result = dict(revision=profile['authority']['current_canon'], sources=sources, rules=rules)
    if full:
        result['documents'] = {name: (Path(root)/name).read_text() for name in sources}
        if any(digest(text.encode()) != sources[name] for name,text in result['documents'].items()):
            raise ValueError('canon changed during read')
    return result


def reviewed(context, reviewer, enabled):
    if context['plan']['task_kind'] not in ANALYTIC_TASKS:
        return dict(state='OUT_OF_SCOPE', reason=context['classification'], findings=[])
    if not enabled or reviewer is None:
        return dict(state='DISABLED' if not enabled else 'UNAVAILABLE', findings=[])
    token = digest(context)
    allowed = {'question'} | {item['source'] for item in context['history']}
    try:
        notes = reviewer(deepcopy(context), token)
        if (type(notes) is not list or len(notes) != len(ROLES)
                or any(type(x) is not dict or set(x) != FIELDS for x in notes)
                or {x['role'] for x in notes} != set(ROLES)):
            raise ValueError('roles')
        for x in notes:
            if (x['request'] != token or type(x['basis']) is not list or not x['basis']
                    or not set(x['basis']) <= allowed or type(x['effect']) is not str
                    or not x['effect'].strip() or len(x['effect']) > 500):
                raise ValueError('unbound finding')
        return dict(state='REVIEWED', findings=deepcopy(notes))
    except Exception:
        # Never pass a partial or stale set, or leak adapter error text.
        return dict(state='INVALID', findings=[])


def prepare(root, runtime, snapshot, ticket, receipt, reviewer, *, full, review_enabled, restore=None, evidence=None):
    role = runtime.coordinate
    rel = runtime.relationship_state
    decision = resolve(ticket['question'], ticket['task'])
    kind, brief, origin = decision.kind, decision.brief, decision.kind_basis
    plan = response_plan(task_kind=kind, brief_requested=brief, relationship_state=rel,
                         namespace=runtime.namespace, coordinate=role)
    speaker = dict(self_reference='俺', address=runtime.boot_state.state['name'],
                   affinity=rel['affinity'], banter=rel['stored_banter'],
                   register=runtime.core['shared_core']['speech_style'], coordinate=role)
    request = dict(question=ticket['question'], turn=ticket['opaque_turn'],
                   version=snapshot['version'], before=snapshot['before'], after=role,
                   history=snapshot['history'], continuity=snapshot['continuity'],
                   history_status=snapshot['history_status'], past_actions='DATA_ONLY',
                   speaker=speaker, classification=origin, plan=dict(task_kind=kind,
                   length=plan['length'], length_basis=decision.length_basis,
                   quality_floor=plan['quality_floor']),
                   preprocessing={k:receipt[k] for k in ('local','sync','readback','ack')},
                   canon=canon_input(root, role, full))
    if restore is not None:
        if (restore['revision']!=request['canon']['revision']
                or not all(speaker.get(k)==v for k,v in restore['speaker'].items())):
            raise ValueError('unverified speaker or canon')
        request['restored'] = deepcopy(restore)
    if evidence is not None:
        request['evidence'] = deepcopy(evidence)
    request['review'] = reviewed(request, reviewer, review_enabled)
    request['limits'] = ('確認できた材料の範囲に限って答える。'
                         if request['review']['state'] in ('INVALID','UNAVAILABLE','DISABLED') else '')
    return request


class SurfaceError(ValueError):
    # Only allowlisted lint codes may cross the generator retry boundary.
    def __init__(self, failures):
        super().__init__(','.join(failures))
        self.retry = 'RECHECK_REQUIRED'
        if 'STACKED_LAUGHTER_FORBIDDEN' in failures:
            self.retry = 'SEPARATE_LAUGHTER'
        elif any('EXASPERATION_MARK' in item or item=='STACKED_HUMOR_MARK' for item in failures):
            self.retry = 'CHECK_HUMOR_MARK_AND_TONE'


def received(context, body, *, quotes=(), laughter=False, tone="NEUTRAL"):
    """Generator-side return format. Compute this from the actual received input."""
    return dict(received=digest(context), body=body, quotes=list(quotes), laughter=laughter, tone=tone)


def checked(context, reply, inspect):
    if type(reply) is not dict or reply.get('received') != digest(context):
        raise ValueError('generation input receipt mismatch')
    body = reply.get('body')
    if not isinstance(body, str) or not body.strip():
        raise ValueError('empty candidate')
    quotes = reply.get('quotes', [])
    if type(quotes) is not list:
        raise ValueError('invalid quotation list')
    originals = [context['question']] + [x['text'] for x in context['history']]
    prose = body
    for quote in quotes:
        if type(quote) is not str or not quote or not any(quote in x for x in originals):
            raise ValueError('unbound quotation')
        spans = [opening + quote + closing for opening, closing in ('「」', '『』', '｢｣', '“”', '""')]
        matches = [(prose.index(span), span) for span in spans if span in prose]
        if not matches:
            raise ValueError('unbound quotation')
        # Hide only the declared occurrence. Deleting it could join standalone
        # laughter on either side into a newly permissible run.
        start, span = min(matches)
        prose = prose[:start] + '\ufffc' + prose[start + len(span):]
    tone=reply.get('tone', 'NEUTRAL')
    if not isinstance(tone,str):raise ValueError('invalid tone')
    failures = surface_violations(prose, tone=tone,
                                  genuine_laughter=reply.get('laughter') is True)
    if failures:
        raise SurfaceError(failures)
    verdict = inspect(deepcopy(context), body)
    if (type(verdict) is not dict or set(verdict) != CHECKS
            or any(v is not True for v in verdict.values())):
        raise ValueError('host inspection incomplete')
    return body


def generate(context, receipt, clock, generator, inspect):
    """All attempts reuse the committed turn. Raw output is never returned alone."""
    errors = []
    for attempt in range(2):
        payload = deepcopy(context)
        outcome = dict(preprocessing_receipt=receipt)
        timing.finish(outcome, clock)
        try:
            reply = generator(payload, tuple(errors))
            if context.get('evidence') and isinstance(reply,dict) and isinstance(reply.get('body'),str):
                from peos_review_gate import review
                from peos_continuity import Hold
                report = review(reply['body'],**context['evidence'])
                if report['holds'] or not report['stable']:
                    raise Hold('draft requires evidence or local realignment')
                reply = dict(reply,body=report['body'])
            body = checked(context, reply, inspect)
            from peos_sync_claims import inspect_prose
            inspect_prose(body,receipt.get('sync'))
            break
        except SurfaceError as exc:
            errors.append(exc.retry)
        except ValueError as exc:
            from peos_continuity import Hold
            if isinstance(exc, Hold):
                raise
            errors.append('INPUT_MISMATCH' if str(exc) == 'generation input receipt mismatch'
                          else 'RECHECK_REQUIRED')
    else:
        raise ValueError('candidate rejected after repair')
    prefix = first_line(receipt, bool(context['limits']))
    outcome['prefix'] = prefix
    prepared = timing.compose(outcome, body)
    if prepared != prefix+'\n\n'+body:
        raise ValueError('incomplete envelope')
    return dict(prepared_response=prepared, first_line=prefix, _accepted_body=body,
                body_sha256=digest(body.encode()), attempt=attempt+1, length=context['plan']['length'],
                length_basis=context['plan']['length_basis'], turn_token=context['turn'],
                prepared_sha256=digest(prepared.encode()), input_sha256=digest(context),
                received_sha256=reply['received'], classification=context['classification'],
                task=context['plan']['task_kind'], review=context['review']['state'],
                rule_hashes={k:v['sha256'] for k,v in context['canon']['rules'].items()},
                sources=context['canon']['sources'], repairs=errors, host_checks='ACCEPTED',
                actual_client_display='UNOBSERVED', generator_started_at='UNOBSERVED')

# Part of the scoped PEOS host interface.

# PEOS reference runtime. The host supplies permissions and durable storage.
