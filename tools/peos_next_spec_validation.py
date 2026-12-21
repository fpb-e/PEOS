"""Hash-bound rev0.325 rule integration; never a live model quality score."""
import hashlib
import json
from pathlib import Path
import re

CID = 'PEOS_REV0.325_20261221'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rule_blocks(root, prefix='prompt'):
    blocks = {}
    for path in sorted((Path(root) / prefix).glob('*.md')):
        owner = path.stem.removeprefix('PEOS_CURRENT_').removesuffix('_JP')
        for block in re.split(r'(?=^### )', path.read_text(), flags=re.M):
            match = re.search(r'^- RULE_ID: `([^`]+)`', block, re.M)
            if match:
                blocks[match[1]] = (owner, block)
    return blocks


def style_replay_errors(root, replay, blocks):
    """Validate the blind-test material and its boundary with actual observations."""
    errors = []
    cases = replay.get('cases', [])
    if [case.get('id') for case in cases] != ['REV322-' + letter for letter in 'ABCDEF']:
        return ['REV322_REPLAY_CASE_SET']
    prior = json.loads((root / 'tests/fixtures/rev321_model_replay.json').read_text())
    if (replay.get('new_case_count') != len(cases)
            or replay.get('inherited_current_cases') != prior['current_case_count']
            or replay.get('current_case_count') != len(cases) + prior['current_case_count']):
        errors.append('REV322_REPLAY_COUNT')
    anthology = (root / 'prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md').read_text()
    for case in cases:
        if (case.get('status') != 'NOT_EXECUTED' or case.get('actual_response') is not None
                or case.get('source_class') != 'SYNTHETIC'):
            errors.append('REV322_CASE_EVIDENCE:' + case['id'])
        if (not case.get('input') or not case.get('expected') or not case.get('rule_ids')
                or any(rule not in blocks for rule in case['rule_ids'])
                or not all(case.get(key) and case[key] in anthology
                           for key in ('title', 'example', 'failure'))):
            errors.append('REV322_CASE_BINDING:' + case['id'])
    if len(cases[-1]['input']) < 12:
        errors.append('REV322_LATE_TURN_COVERAGE')
    return errors


def next_spec_errors(root):
    root = Path(root)
    errors = []
    delta = json.loads((root / 'admin/REV0.325_RULE_DELTA.json').read_text())
    trace = json.loads((root / 'admin/REV0.325_REQUIREMENT_TRACEABILITY.json').read_text())
    blocks = rule_blocks(root)
    previous = rule_blocks(root, 'history/rev0.324/prompt')
    if (len(blocks) != 444 or set(blocks) != set(previous)
            or delta.get('new_rule_ids') != [] or delta.get('removed_rule_ids') != []
            or delta.get('inherited_rule_count') != 444):
        errors.append('REV325_INHERITED_RULE_SET_DIFFERS')
    requirements = trace.get('requirements', [])
    if (trace.get('target_revision') != 'rev0.325' or trace.get('build_id') != CID
            or trace.get('requirement_count') != len(requirements)
            or len({item['id'] for item in requirements}) != len(requirements)):
        errors.append('REV325_TRACE_SCOPE')
    by_id = {item['id']: item for item in requirements}
    groups = trace.get('source_requirement_groups', [])
    if (not isinstance(groups, list)
            or trace.get('source_requirement_group_count') != len(groups)
            or len({x.get('id') for x in groups}) != len(groups)):
        errors.append('REV325_SOURCE_GROUP_SCOPE')
    else:
        for group in groups:
            bindings = group.get('existing_rule_bindings', [])
            references = group.get('existing_rule_ids', [])
            if (not references or not isinstance(references, list)
                    or len(references) != len(set(references))
                    or not isinstance(bindings, list)
                    or {x.get('rule_id') for x in bindings} != set(references)
                    or len(bindings) != len(references)
                    or any(x.get('rule_id') not in blocks
                           or blocks[x['rule_id']][0] != x.get('owner')
                           for x in bindings)):
                errors.append('REV325_SOURCE_GROUP_OWNER:' + str(group.get('id')))
    for item in requirements:
        owner, block = blocks.get(item['rule_id'], ('', ''))
        match = re.search(r'^- REQUIREMENT: (.*)$', block, re.M)
        if owner != item['owner']:
            errors.append('REV325_OWNER:' + item['id'])
        if not match or digest(match[1].encode()) != item.get('active_requirement_sha256'):
            errors.append('REV325_REQUIREMENT_BINDING:' + item['id'])
    declared = delta.get('changed_existing_rules', {})
    actual = {rid for rid in blocks.keys() & previous.keys() if blocks[rid] != previous[rid]}
    if actual != set(declared):
        errors.append('REV325_UNDECLARED_RULE_EDIT')
    for rid, item in declared.items():
        if rid not in blocks or rid not in previous:
            errors.append('REV325_UNKNOWN_CHANGED_RULE:' + rid)
            continue
        owner, block = blocks[rid]
        if (owner != previous[rid][0] or owner != item.get('owner')
                or digest(previous[rid][1].encode()) != item.get('previous_block_sha256')
                or digest(block.encode()) != item.get('current_block_sha256')
                or not item.get('source_requirement_ids')
                or any(x not in by_id or by_id[x]['rule_id'] != rid for x in item['source_requirement_ids'])):
            errors.append('REV325_CHANGE_BINDING:' + rid)
    for path, expected in delta.get('historical_trace_sha256', {}).items():
        if not (root / path).is_file() or digest((root / path).read_bytes()) != expected:
            errors.append('REV325_HISTORICAL_TRACE_MUTATED:' + path)
    for path, expected in delta.get('historical_fixture_sha256', {}).items():
        if not (root / path).is_file() or digest((root / path).read_bytes()) != expected:
            errors.append('REV325_HISTORICAL_FIXTURE_MUTATED:' + path)
    previous_trace = json.loads((root / 'admin/REV0.324_REQUIREMENT_TRACEABILITY.json').read_text())
    for item in previous_trace['requirements']:
        if item['rule_id'] not in declared:
            block = blocks.get(item['rule_id'], ('', ''))[1]
            match = re.search(r'^- REQUIREMENT: (.*)$', block, re.M)
            if not match or digest(match[1].encode()) != item['active_requirement_sha256']:
                errors.append('REV325_UNDECLARED_PREVIOUS_BINDING_CHANGE:' + item['id'])
    for path in (root / 'prompt').glob('*.md'):
        head = path.read_text().split('## 0. 文書の役割', 1)[0]
        if ('現行指定はrev0.325' not in head or '所有者の明示採用' not in head
                or '`ACCEPTED_BY_OWNER / CURRENT_CANON_rev0.325`' not in head
                or 'PEOS_GITHUB_PACKAGE_rev0.324.zip' not in head):
            errors.append('REV325_HEADER_AUTHORITY:' + path.name)
    runtime = (root / 'prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md').read_text()
    if 'run_MAGI_only_if_delta_exists()' in runtime:
        errors.append('REV325_OLD_MAGI_GATE_REMAINS')
    for role in ('MELCHIOR（合理）', 'BALTHASAR（倫理）', 'CASPER（人間）'):
        if role not in blocks.get('PHILOSOPHY.MAGI', ('', ''))[1]:
            errors.append('REV325_MAGI_ROLE:' + role)
    current = json.loads((root / 'tests/fixtures/rev325_model_replay.json').read_text())
    if (current.get('status') != 'NOT_EXECUTED' or current.get('live_model_pass') is not False
            or current.get('current_case_count') != 121 or current.get('new_case_count') != 0
            or current.get('cases') != [] or current.get('revision') != 'rev0.325'):
        errors.append('REV325_MODEL_RESULT_OVERCLAIM')
    prior_current = json.loads((root / 'tests/fixtures/rev324_model_replay.json').read_text())
    if prior_current.get('current_case_count') != 121 or prior_current.get('status') != 'NOT_EXECUTED':
        errors.append('REV324_REPLAY_SCOPE')
    replay = json.loads((root / 'tests/fixtures/rev323_model_replay.json').read_text())
    if replay.get('status') != 'NOT_EXECUTED' or replay.get('live_model_pass') is not False:
        errors.append('REV323_MODEL_RESULT_OVERCLAIM')
    prior_replay = json.loads((root / 'tests/fixtures/rev322_model_replay.json').read_text())
    errors.extend(style_replay_errors(root, prior_replay, blocks))
    if ([case.get('id') for case in replay.get('cases', [])] != ['REV323-' + str(i) for i in range(1, 9)]
            or replay.get('current_case_count') != prior_replay['current_case_count'] + 8
            or any(not case.get('turns') or not case.get('review') or
                   any(not turn.get('input') or not turn.get('response') for turn in case['turns'])
                   or any(rule not in blocks for rule in case['rule_ids']) for case in replay['cases'])):
        errors.append('REV323_CASE_EVIDENCE')
    return errors
