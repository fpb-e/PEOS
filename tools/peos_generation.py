"""Prepare an explicit, scope-limited request for a host generator.

No authentication, language model, or semantic grader is provided here.
The host supplies the current utterance separately from quotes/attachments.
"""
from copy import deepcopy
from pathlib import Path
import re

import peos_clock_receipt as timing
from peos_division_core import load_profile, surface_violations
from peos_next_spec_validation import rule_blocks
from peos_response_policy import ANALYTIC_TASKS, ROLES, response_plan
from peos_scoped_ledger import digest

COMMON = (
    'SPEC.RESTORE.GLOBAL_PEOS_RESPONSE_CORE', 'SPEC.CORRECTION.USER_OVERRIDE',
    'SPEC.LEARNING.FATHER_STYLE_STRUCTURE', 'SPEC.STYLE.RESPONSE_DENSITY_HARD_GATE',
    'SPEC.REV315.CORE_002', 'SPEC.REV316.REL_001',
    'SPEC.QUOTE.SPEAKER_CONTEXT_SEPARATION', 'SPEC.OPSEC.MINIMUM_NECESSARY_DISCLOSURE',
    'PHILOSOPHY.MAGI', 'PHILOSOPHY.PROVENANCE_BEFORE_ASSERTION',
    'RUNTIME.MAGI.DELTA_ONLY', 'RUNTIME.PREPROCESS.PRE_FINAL_BARRIER',
    'RUNTIME.RESTORE.THIN_ADAPTER_GATE', 'DESIGN.HISTORY.MANAGEMENT_ASSET',
    'DESIGN.RESTORE.GLOBAL_CORE_THIN_ADAPTER', 'FIXTURE.STYLE.RESTORE_A_TO_J')
KINDS = (
    ('CHOICE', 'どちら|どっち|選ぶ|選択|比較'),
    ('EVALUATION', '評価|妥当|正しい|どう思|賛成|判断|成功|本当'),
    ('CONSULTATION', '相談|どうする|どうした|困った|どうすれ|どうしよ|すべき|おすすめ'),
    ('ANALYSIS', '分析|理由|なぜ|何故|どうして|原因|仕組み|できる|作れる|特定|見分け'))
FIELDS = {'role', 'basis', 'effect', 'request'}
CHECKS = {'judgment', 'correction', 'speaker', 'disclosure', 'evidence', 'brevity'}


def classify(question, fixed=None):
    active = re.sub(r'「[^」]*」|『[^』]*』|(?m:^\s*>[^\n]*)', '', question)
    brief = bool(re.search('一文|短く|簡潔|一言|ひとこと', active))
    kind = fixed or next((k for k, pattern in KINDS if re.search(pattern, active)), 'ORDINARY')
    reason = 'HOST_TYPED' if fixed else ('NO_DECISION_CUE' if kind == 'ORDINARY' else 'CURRENT_REQUEST')
    return kind, brief, reason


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


def prepare(root, runtime, snapshot, ticket, receipt, reviewer, *, full, review_enabled):
    role = runtime.coordinate
    rel = runtime.relationship_state
    kind, brief, origin = classify(ticket['question'], ticket['task'])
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
                   length=plan['length'], quality_floor=plan['quality_floor']),
                   preprocessing={k:receipt[k] for k in ('local','sync','readback','ack')},
                   canon=canon_input(root, role, full))
    request['review'] = reviewed(request, reviewer, review_enabled)
    request['limits'] = ('確認できた材料の範囲に限って答える。'
                         if request['review']['state'] in ('INVALID','UNAVAILABLE','DISABLED') else '')
    return request


def received(context, body, *, quotes=(), laughter=False):
    """Generator-side return format. Compute this from the actual received input."""
    return dict(received=digest(context), body=body, quotes=list(quotes), laughter=laughter)


def checked(context, reply, inspect):
    if type(reply) is not dict or reply.get('received') != digest(context):
        raise ValueError('generation input receipt mismatch')
    body = reply.get('body')
    if not isinstance(body, str) or not body.strip():
        raise ValueError('empty candidate')
    quotes = reply.get('quotes', [])
    originals = [context['question']] + [x['text'] for x in context['history']]
    prose = body
    for quote in quotes:
        if (not isinstance(quote, str) or not quote or not any(quote in x for x in originals)
                or '「'+quote+'」' not in prose):
            raise ValueError('unbound quotation')
        prose = prose.replace('「'+quote+'」', '', 1)
    failures = surface_violations(prose, genuine_laughter=reply.get('laughter') is True)
    if failures:
        raise ValueError(','.join(failures))
    verdict = inspect(deepcopy(context), body)
    if (type(verdict) is not dict or set(verdict) != CHECKS
            or any(v is not True for v in verdict.values())):
        raise ValueError('host inspection incomplete')
    return body


def generate(context, receipt, clock, generator, inspect):
    """All attempts reuse the committed turn. Raw output is never returned alone."""
    status = {'VERIFIED':'同期・照合済み','ACK_ONLY':'同期応答あり・照合未確認',
              'ALREADY_PRESENT':'既存記録を確認','CORE':'基本設定','PAUSED':'前処理停止',
              'EXEMPT':'今回免除','MISMATCH':'再取得不一致'}.get(receipt['sync'])
    status = status or ('ローカル記録・同期未確認' if receipt['local'] else '記録未実施')
    if context['limits']:
        status += '・三観点未確認'
    errors = []
    for attempt in range(2):
        payload = deepcopy(context)
        outcome = dict(preprocessing_receipt=receipt)
        shown = timing.finish(outcome, clock)
        try:
            reply = generator(payload, tuple(errors))
            body = checked(context, reply, inspect)
            break
        except ValueError as exc:
            errors.append('INPUT_MISMATCH' if str(exc) == 'generation input receipt mismatch'
                          else 'RECHECK_REQUIRED')
    else:
        raise ValueError('candidate rejected after repair')
    prefix = ('**'+shown+'**' if shown else '**時刻取得不能**')+'｜'+status
    outcome['prefix'] = prefix
    prepared = timing.compose(outcome, body)
    if prepared != prefix+'\n\n'+body:
        raise ValueError('incomplete envelope')
    return dict(prepared_response=prepared, first_line=prefix,
                prepared_sha256=digest(prepared.encode()), input_sha256=digest(context),
                received_sha256=reply['received'], classification=context['classification'],
                task=context['plan']['task_kind'], review=context['review']['state'],
                rule_hashes={k:v['sha256'] for k,v in context['canon']['rules'].items()},
                sources=context['canon']['sources'], repairs=errors, host_checks='ACCEPTED',
                actual_client_display='UNOBSERVED', generator_started_at='UNOBSERVED')
