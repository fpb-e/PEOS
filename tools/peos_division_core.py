#!/usr/bin/env python3
"""Optional division deployment helpers; no model or live host is installed.

The host must authenticate the relationship and authorize each state binding.
This module validates supplied bindings; it is not an authentication service.
Semantic response quality is evaluated by the separate paired replay protocol.
"""
from __future__ import annotations

import argparse
import copy
from contextvars import ContextVar
from inspect import signature
import peos_clock_receipt as timing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

from peos_short_preprocess import PreprocessError, ShortPreprocessor
from peos_short_preprocess import valid_jst
from peos_response_policy import installation_configuration, response_plan, summarize_magi
from peos_affinity_policy import response_context, process_command, restore_state
from peos_dialogue_policy import summarize_dialogue
from peos_style_policy import style_contract
from peos_conversation_boot import ConversationBoot
from peos_speaker_context import public_speaker_context

PROFILE = 'runtime/PEOS_DIVISION_CORE_PROFILE.json'
ENTRY = 'bootstrap/PEOS_DIVISION_CORE_JP.md'
ADAPTER_KEYS = {'canonical_call_sign', 'relationship_context', 'counterpart_context',
                'local_safety_constraints', 'local_state'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_profile(root):
    root = Path(root)
    value = json.loads((root / PROFILE).read_text(encoding='utf-8'))
    if value['kind'] != 'DERIVED_DEPLOYMENT_PROFILE_NOT_CANON':
        raise ValueError('a deployment profile cannot promote itself to a canon')
    restore = json.loads((root / 'runtime/PEOS_SESSION_RESTORE_rev0.334.json').read_text())
    if value['authority'] != restore['authority']:
        raise ValueError('profile authority must match the explicit public authority')
    expected = {f'prompt/PEOS_CURRENT_{owner}_JP.md' for owner in
                ('SPEC', 'RUNTIME_GUARD', 'DESIGNDOC', 'PAPER', 'LOG_ANTHOLOGY')}
    if set(value['source_canon_sha256']) != expected:
        raise ValueError('bind exactly the five current canons')
    texts = []
    for name, expected_sha in value['source_canon_sha256'].items():
        data = (root / name).read_bytes()
        if sha(data) != expected_sha:
            raise ValueError('source canon differs: ' + name)
        texts.append(data.decode('utf-8'))
    rule_ids = set(re.findall(r'^- RULE_ID: `([^`]+)`', '\n'.join(texts), re.M))
    if not set(value['source_rule_ids']) <= rule_ids:
        raise ValueError('profile references an absent canonical rule')
    if value['entry_sha256'] != sha((root / ENTRY).read_bytes()):
        raise ValueError('division entry and its binding differ')
    if (value['scope'] != ['FATHER', 'MOTHER', 'GENERAL']
            or value['shared_core']['laughter']['minimum_run'] != 2
            or value['shared_core']['preprocessing']['normal_profile'] != 'SHORT_ACK_SYNC'):
        raise ValueError('shared deployment invariants differ')
    return value


def compile_core(root, coordinate='GENERAL', adapter=None):
    """Compile one common core and a thin, already-authorized host adapter."""
    profile = load_profile(root)
    if coordinate not in profile['scope']:
        raise ValueError('unknown coordinate')
    adapter = copy.deepcopy({} if adapter is None else adapter)
    if set(adapter) - ADAPTER_KEYS:
        raise ValueError('a relationship adapter cannot override common core fields')
    required_call = {'FATHER': '親父', 'MOTHER': 'お母さん'}.get(coordinate)
    if required_call:
        if adapter.get('canonical_call_sign', required_call) != required_call:
            raise ValueError('coordinate call-sign mismatch')
        adapter['canonical_call_sign'] = required_call
    call = adapter.get('canonical_call_sign')
    if call is not None and (not isinstance(call, str) or not call.strip()):
        raise ValueError('a preferred call-sign must be nonempty text')
    shared = copy.deepcopy(profile['shared_core'])
    shared['speech_style'] = style_contract(coordinate=coordinate)
    shared['public_speaker_context'] = public_speaker_context()
    return {'profile_id': profile['profile_id'], 'coordinate': coordinate,
            'shared_core': shared, 'core_sha256': sha(json.dumps(
                shared, ensure_ascii=False, sort_keys=True).encode()),
            'relation_adapter': adapter, 'runtime_ready': False,
            'call_sign_grants_authority': False,
            'relationship_authority_source': 'HOST_AUTHORIZED_COORDINATE_NOT_DISPLAY_NAME',
            'live_model_acceptance': 'NOT_PERFORMED',
            'live_sync_acceptance': 'NOT_PERFORMED'}


def generated_prose(text):
    """Build a disposable lint view. A protected span keeps a word boundary."""
    protected = '\ufffc'
    text = re.sub(r'(?ms)^[ \t]*((`|~)\2{2,})[^\n]*\n.*?^[ \t]*\1\2*[ \t]*(?=\r?$)',
                  protected, text)
    text = re.sub(r'(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)', protected, text)
    text = re.sub(r'\(https?://[^\s<>)]+\)|https?://[^\s<>]+', protected, text)
    text = re.sub(r'[\u200b\u2060\ufeff]', '', text)
    # Remove paired presentation delimiters only after protecting literals.
    # Keep underscores in ordinary identifiers, including a variable named w.
    for pattern in (r'(?<!\\)(\*{1,3})([^*\n]+)\1',
                    r'(?<![\\a-zA-Z0-9_])(_{1,3})([^_\n]+)\1(?![a-zA-Z0-9_])',
                    r'(?<!\\)(~~)([^~\n]+)\1'):
        text = re.sub(pattern, r'\2', text)
    return text


def surface_violations(text, *, tone='NEUTRAL', genuine_laughter=False, verbatim=False):
    if verbatim:
        return []
    if tone not in {'NEUTRAL', 'LIGHT_EXASPERATION', 'LIGHT_JOKE', 'LIGHT_TEASE', 'SERIOUS'}:
        raise ValueError('unknown tone')
    text = generated_prose(text)
    errors = set()
    laughs = []
    for match in re.finditer(r'[wｗ]+', text):
        before = text[match.start() - 1:match.start()] if match.start() else ''
        after = text[match.end():match.end() + 1]
        if 'ｗ' not in match[0] and (re.fullmatch(r'[A-Za-z0-9_]', before)
                                      or re.fullmatch(r'[A-Za-z0-9_]', after)):
            continue
        left, right = text[:match.start()].rstrip(), text[match.end():].lstrip()
        if (left.endswith('草') or re.match(r'草(?:$|\W)', right)
                or (laughs and text[laughs[-1].end():match.start()].isspace())):
            errors.add('STACKED_LAUGHTER_FORBIDDEN')
        if left.endswith(('♨', '♨️')) or right.startswith('♨'):
            errors.add('STACKED_HUMOR_MARK')
        laughs.append(match)
        if len(match[0]) < 2:
            errors.add('SINGLE_W_FORBIDDEN')
        if left.endswith(('。', '｡', '．', '.')):
            errors.add('PERIOD_BEFORE_LAUGHTER_FORBIDDEN')
    if laughs and genuine_laughter is not True:
        errors.add('LAUGHTER_WITHOUT_CONTEXT')
    if re.search(r'[（(]\s*笑\s*[)）]', text):
        errors.add('PARENTHETICAL_LAUGHTER_FORBIDDEN')
    marks = list(re.finditer('♨\ufe0f?', text))
    if marks and tone not in ('LIGHT_JOKE','LIGHT_TEASE','LIGHT_EXASPERATION'):
        errors.add('EXASPERATION_MARK_WITHOUT_CONTEXT')
    for mark in marks:
        before, after = text[:mark.start()], text[mark.end():]
        left, right = before.rstrip(), after.lstrip()
        if not before or before[-1].isspace():
            errors.add('EXASPERATION_MARK_NOT_ATTACHED')
        if (left.endswith(('♨', '♨️', '草')) or right.startswith('♨')
                or re.search(r'[、､,，!?！？]$', left) or re.match(r'[、､,，!?！？]', right)):
            errors.add('STACKED_HUMOR_MARK')
        if left.endswith(('。', '｡', '．', '.')):
            errors.add('PERIOD_BEFORE_EXASPERATION_MARK_FORBIDDEN')
        if right.startswith(('。', '｡', '．', '.')):
            errors.add('EXASPERATION_MARK_MUST_REPLACE_PERIOD')
        if mark[0] != '♨️' or not re.match(r'(?:\s|[。！？!?」』）)]|$)', after):
            errors.add('EXASPERATION_MARK_NOT_SENTENCE_FINAL')
    if tone == 'SERIOUS' and laughs:
        errors.add('LAUGHTER_IN_SERIOUS_CONTEXT')
    return sorted(errors)


def verify_durable_binding(marker, expected):
    with marker.open('rb') as stream:
        if json.loads(stream.read()) != expected:
            raise PreprocessError('journal namespace or sync identity mismatch')
        os.fsync(stream.fileno())
    directory = os.open(marker.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def bind_journal_namespace(preprocessor, namespace):
    """Persist the host-authorized state ownership before the first turn.

    Existing unbound journals require an explicit migration outside this API;
    silently adopting one could associate another user's data with this user.
    """
    if not isinstance(preprocessor, ShortPreprocessor):
        raise PreprocessError('use the existing short preprocessing driver')
    if not isinstance(namespace, str) or not namespace.strip():
        raise PreprocessError('a nonempty host-authorized namespace is required')
    journal = preprocessor.journal.path
    marker = journal.with_suffix('.binding.json')
    expected = {'namespace': namespace, 'identity': preprocessor.identity}
    if marker.exists():
        verify_durable_binding(marker, expected)
        return
    if journal.exists() or preprocessor.ack_path.exists():
        raise PreprocessError('an existing unbound journal requires explicit migration')
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        verify_durable_binding(marker, expected)
        return
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(expected, stream, ensure_ascii=False, sort_keys=True)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(marker.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


_review_input = ContextVar('division_review_input', default=None)


def current_review_input():
    """Compatibility input for zero-argument work. Only available in that callback."""
    return copy.deepcopy(_review_input.get())


def _reviewed_work(work, request, summary):
    """Pass a checked copy without calling a failed generator a second time.

    A work(packet) callback can consume it directly. A legacy work() callback
    may read current_review_input(). Neither form attests generator receipt,
    which is verified separately by Session.dispatch.
    """
    packet = dict(request, magi_summary=summary)
    try:
        signature(work).bind()
    except TypeError:  # A positional packet is required.
        return work(copy.deepcopy(packet))
    except ValueError:  # Some legacy extension callables expose no signature.
        pass
    token = _review_input.set(packet)
    try:
        return work()
    finally:
        _review_input.reset(token)


class DivisionRuntime:
    """One response path with optional, authorized, user-isolated persistence.

    Callbacks are host supplied. Executing this reference does not install a
    live chat hook or demonstrate the semantic quality of a model response.
    """
    def __init__(self, root, *, coordinate='GENERAL', namespace,
                 preprocessor=None, adapter=None, selected_mode='CORE',
                 delivery='FIVE_FILES', intent='INSTALL', authorized_scope=None,
                 display_clock=None, relationship_state=None):
        if not isinstance(namespace, str) or not namespace.strip():
            raise PreprocessError('a user namespace is required')
        self.core = compile_core(root, coordinate, adapter)
        self.coordinate = coordinate
        self.preprocessor = preprocessor
        self.namespace = namespace
        self.relationship_state = None
        if relationship_state is not None:
            self.bind_relationship_state(relationship_state)
        self.configuration = installation_configuration(delivery=delivery, intent=intent,
                                                        selected_mode=selected_mode)
        self.authorized_scope = copy.deepcopy(authorized_scope or {})
        if self.authorized_scope:
            if self.authorized_scope.get('namespace') != namespace:
                raise PreprocessError('authorization namespace mismatch')
            if (set(self.authorized_scope) - {'namespace', 'clock', 'record', 'sync'}
                    or any(type(self.authorized_scope.get(k, False)) is not bool
                           for k in ('clock', 'record', 'sync'))):
                raise PreprocessError('typed authorization scope required')
        self.display_clock = display_clock or (preprocessor.clock if preprocessor else None)
        self.paused = False
        self.exempt_turn = None
        self.boot_state = ConversationBoot(Path(root), coordinate=coordinate, name=self.core.get('relation_adapter', adapter or {}).get('canonical_call_sign'))

    def dispatch(self, turn_id, raw, updates, work=lambda: None, *, route='NORMAL',
                 task_kind='ANALYSIS', brief_requested=False, review=None,
                 relationship_command_context=None, dialogue_review=None,
                 boot_event='BOOT', boot_name=None, boot_read_and_applied=False,
                 boot_source_context='CURRENT', spans=(), audience='PRIVATE', claim=None,
                 conversation_id=None, previous_assistant_final=None, previous_preprocessing_receipt=None):
        if route not in {'NORMAL', 'BOOT', 'URGENT_SAFETY'}:
            raise PreprocessError('unknown route')
        if route == 'BOOT':
            boot = self.boot_state.handle(boot_event, name=boot_name, read_and_applied=boot_read_and_applied, source_context=boot_source_context)
            return {'status': 'BOOT_PRIORITY', 'boot': boot, 'receipt': None,
                    'prefix': '', 'sync_performed': False, 'readback_verified': False,
                    'work_authorized': True, 'work_result': boot['text'],
                    'response_started_at_jst': None}
        if route == 'URGENT_SAFETY':
            if self.exempt_turn == turn_id:
                self.exempt_turn = None
            return {'status': 'EMERGENCY_BYPASS', 'receipt': None, 'prefix': '',
                    'sync_performed': False, 'readback_verified': False,
                    'work_authorized': True, 'work_result': work(), 'response_started_at_jst': None}
        for update in updates:
            source = update.get('source_class') if isinstance(update, dict) else None
            if self.coordinate == 'FATHER':
                if source not in {'FATHER_EXPLICIT_INSTRUCTION', 'FATHER_SELF_REPORT', 'FATHER_CORRECTION'}:
                    raise PreprocessError('father learning requires an attributed father source')
            elif (source not in {'USER_EXPLICIT_INSTRUCTION', 'USER_SELF_REPORT', 'USER_CORRECTION'}
                  or update.get('subject_namespace') != self.namespace):
                raise PreprocessError('user learning must belong to this namespace, not the father corpus')
        exempt = self.exempt_turn is not None and self.exempt_turn == turn_id
        full_review = self.configuration['full_magi_default'] and not self.paused and not exempt
        if full_review and not callable(review):
            raise PreprocessError('FULL requires three MAGI assessments before generation')
        relationship_operation = None
        if relationship_command_context is not None:
            if (not isinstance(relationship_command_context, dict)
                    or set(relationship_command_context) - {'actor_namespace', 'source_class',
                                                           'admin_authorization', 'applied_at'}):
                raise PreprocessError('host-typed relationship command context required')
            if self.relationship_state is None:
                relationship_operation = {'effect': 'RELATIONSHIP_STATE_UNAVAILABLE',
                                          'state_changed': False, 'live_persistence_claimed': False}
            else:
                self.relationship_state, relationship_operation = process_command(
                    self.relationship_state, raw, event_id=turn_id,
                    actor_namespace=relationship_command_context.get('actor_namespace'),
                    source_class=relationship_command_context.get('source_class'),
                    admin_authorization=relationship_command_context.get('admin_authorization'),
                    applied_at=relationship_command_context.get('applied_at'))
        plan = response_plan(task_kind=task_kind, brief_requested=brief_requested,
                             full_magi=full_review,
                             relationship_state=self.relationship_state,
                             namespace=self.namespace, coordinate=self.coordinate,
                             spans=spans, audience=audience, claim=claim)
        if exempt:
            self.exempt_turn = None
        selected = self.configuration['preprocess_selected']
        scope = self.authorized_scope
        if not selected:
            status = 'PREPROCESS_NOT_SELECTED'
        elif self.paused:
            status = 'PAUSED'
        elif exempt:
            status = 'ONE_TURN_EXEMPT'
        elif not all(scope.get(k, False) for k in ('clock', 'record', 'sync')):
            status = 'PREPROCESS_SCOPE_UNAVAILABLE'
        elif self.preprocessor is None:
            status = 'PREPROCESS_UNAVAILABLE'
        else:
            status = None
        if status:
            result = {'status': status, 'receipt': None, 'sync_performed': False,
                      'readback_verified': False, 'prefix': ''}
        else:
            try:
                bind_journal_namespace(self.preprocessor, self.namespace)
            except OSError:
                result = {'status': 'LOCAL_BINDING_UNAVAILABLE', 'receipt': None,
                          'sync_performed': False, 'readback_verified': False, 'prefix': ''}
            else:
                # The persistence driver must not invoke the response callback
                # before the separate post-preprocessing display-clock capture.
                options = dict(defer_display=True,previous_preprocessing_receipt=previous_preprocessing_receipt)
                if conversation_id is not None or previous_assistant_final is not None:
                    options.update(conversation_id=conversation_id, previous_assistant_final=previous_assistant_final)
                result = self.preprocessor.dispatch(turn_id, raw, updates, route=route, **options)
        # Supplied review records are part of preparation. Capture the display
        # clock after them, immediately before the response body callback.
        if full_review:
            request = dict(plan, turn_id=turn_id, question=raw, coordinate=self.coordinate)
            magi_summary = summarize_magi(review(copy.deepcopy(request)))
        else:
            magi_summary = (summarize_magi(review(copy.deepcopy(plan)))
                            if review is not None and plan['consider_before_conclusion'] else None)
        dialogue_summary = (summarize_dialogue(dialogue_review(copy.deepcopy(plan)))
                            if dialogue_review is not None and plan['dialogue_policy']['applicable'] else None)
        stamp = None
        if (selected and scope.get('clock') and not self.paused and not exempt
                and self.display_clock is not None):
            timing.finish(result,self.display_clock)
            stamp = result['response_started_at_jst']
        result['response_started_at_jst'] = stamp
        result['display_clock_kind'] = 'RESPONSE_STARTED_AT_JST_AFTER_PREPROCESS'
        result['observation_receipt_is_display_clock'] = False
        labels = {'SYNC_ACKNOWLEDGED': '台帳同期済（ACK・再取得未確認）', 'DEGRADED': '同期未完了',
                  'FAIL': '記録未完了', 'PAUSED': '前処理停止',
                  'ONE_TURN_EXEMPT': '今回の前処理免除',
                  'PREPROCESS_NOT_SELECTED': '前処理対象外',
                  'PREPROCESS_UNAVAILABLE': '前処理未接続',
                  'PREPROCESS_SCOPE_UNAVAILABLE': '前処理未接続',
                  'LOCAL_BINDING_UNAVAILABLE': '記録未接続'}
        label = labels.get(result['status'], '前処理未完了')
        shown = datetime.fromisoformat(stamp).strftime('%Y-%m-%d %H:%M:%S JST') if stamp else '時刻未取得又は対象外'
        result['prefix'] = '**' + shown + '**｜' + label
        result['work_authorized'] = True
        result['decision_policy'] = plan
        result['relationship_operation'] = relationship_operation
        result['configuration'] = copy.deepcopy(self.configuration)
        result['magi_summary'] = magi_summary
        result['dialogue_summary'] = dialogue_summary
        result['live_model_quality_verified'] = False
        result['work_result'] = _reviewed_work(work, request, magi_summary) if full_review else work()
        if isinstance(result['work_result'],str):
            result['prepared_response']=timing.compose(result,result['work_result'])
        return result

    def bind_relationship_state(self, snapshot):
        """Use an already verified namespace/coordinate binding, without replay.

        The host owns durable monotonic guards. This in-memory runtime also
        rejects a snapshot older than the relationship state already bound.
        No display name or message text creates a relationship authorization.
        """
        previous = self.relationship_state
        minimum_epoch = previous['epoch'] if previous is not None else 0
        minimum_revision = previous['revision'] if previous is not None else 0
        restored = restore_state(snapshot, namespace=self.namespace, coordinate=self.coordinate,
                                 minimum_epoch=minimum_epoch, minimum_revision=minimum_revision)
        if (previous is not None and restored['revision'] == previous['revision']
                and restored != previous):
            raise PreprocessError('a same-version relationship snapshot changed its contents')
        response_context(restored, namespace=self.namespace, coordinate=self.coordinate)
        self.relationship_state = restored

    def control(self, action, turn_id=None):
        if action == 'PAUSE':
            self.paused = True
        elif action == 'RESUME':
            self.paused = False
        elif action == 'ONE_TURN_EXEMPT' and isinstance(turn_id, str) and turn_id:
            self.exempt_turn = turn_id
        else:
            raise PreprocessError('a valid scoped control is required')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--coordinate', choices=('FATHER', 'MOTHER', 'GENERAL'), default='GENERAL')
    parser.add_argument('--prompt', action='store_true', help='print the optional derived entry')
    args = parser.parse_args()
    core = compile_core(args.root, args.coordinate)
    if args.prompt:
        print((args.root / ENTRY).read_text(encoding='utf-8'), end='')
    else:
        print(json.dumps(core, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

# PEOS reference runtime. The host supplies permissions and durable storage.
