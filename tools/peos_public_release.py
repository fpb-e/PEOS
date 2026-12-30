#!/usr/bin/env python3
"""Validation of the deliberately source-free public PEOS distribution.

This is an explicit publication policy, not a general secret scanner. It does
not recreate or verify the absent private conversation/image corpus.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tif',
                  '.tiff', '.svg', '.heic', '.heif', '.avif', '.ico'}
ARCHIVE_SUFFIXES = {'.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz'}
VIDEO_SUFFIXES = {'.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi'}
PRIVATE_ROOTS = {'source', 'incident', 'attachments', 'upload', 'uploads'}
PRIVATE_NAMES = {'peos_turn_time_ledger.jsonl', 'father_direct_ledger.jsonl',
                 'events.jsonl', 'attachment_ledger.json', 'source_coverage.json',
                 'peos_preprocess_restore_state.json',
                 'peos_continuity_truth_bootstrap.json'}
OWNERS = ('SPEC', 'RUNTIME_GUARD', 'DESIGNDOC', 'PAPER', 'LOG_ANTHOLOGY')
LIVE_ID = re.compile(r'(?<![A-Za-z0-9])(?:libfile[_-](?:[0-9a-f]{1,12}_f-)?[0-9a-f]{16,}|file[_-][0-9a-f]{24,})')
# Immutable public package already published by PR #5. A filename alone does
# not permit an archive; different bytes or another path remain forbidden.
DISTRIBUTION_ARCHIVES = {
    'downloads/PEOS_GITHUB_PACKAGE_rev0.318.zip': '2d658c5cbf704ff14b74acceb0462b1e914240c39a80778136a9427548247c0c',
    'downloads/PEOS_GITHUB_PACKAGE_rev0.319.zip': '4aadc7a608995602b62826abe75410e1bbb01cda13e968c364f5ec1e75fc694c',
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def files(root):
    root = Path(root)
    return sorted((p for p in root.rglob('*')
                   if '.git' not in p.relative_to(root).parts and (p.is_file() or p.is_symlink())),
                  key=lambda p: p.relative_to(root).as_posix())


def forbidden_file(relative, data, excluded_original_sha256=()):
    """Check publication scope and known excluded originals, including renames."""
    path = Path(relative)
    parts = [p.casefold() for p in path.parts]
    leaf = path.name.casefold()
    issues = []
    data_sha256 = digest(data)
    distribution_archive = DISTRIBUTION_ARCHIVES.get(path.as_posix()) == data_sha256
    if any(p in PRIVATE_ROOTS for p in parts):
        issues.append('PRIVATE_SOURCE_DIRECTORY')
    if (leaf in PRIVATE_NAMES or 'father_learning_projection' in leaf
            or (('session_log' in leaf or 'session_bundle' in leaf)
                and path.suffix.lower() != '.py' and not leaf.endswith('_schema.json'))
            or path.suffix.lower() == '.jsonl'):
        issues.append('RAW_CONVERSATION_OR_PRIVATE_STATE')
    if path.suffix.lower() in IMAGE_SUFFIXES:
        issues.append('IMAGE_EXTENSION')
    if path.suffix.lower() in VIDEO_SUFFIXES:
        issues.append('VIDEO_EXTENSION')
    if (data[4:8] == b'ftyp' or (data[:4] == b'RIFF' and data[8:12] == b'AVI ')):
        issues.append('VIDEO_BYTES')
    if (data.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a', b'BM',
                         b'II*\x00', b'MM\x00*', b'\x00\x00\x01\x00'))
            or (data[:4] == b'RIFF' and data[8:12] == b'WEBP')
            or re.match(br'\s*(?:<\?xml[^>]*>\s*)?<svg(?:\s|>)', data)):
        issues.append('IMAGE_BYTES')
    if not distribution_archive and (path.suffix.lower() in ARCHIVE_SUFFIXES
            or data.startswith((b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08', b'7z\xbc\xaf\x27\x1c', b'Rar!'))):
        issues.append('EMBEDDED_ARCHIVE')
    if data_sha256 in excluded_original_sha256:
        issues.append('EXCLUDED_ORIGINAL_BYTES')
    if distribution_archive:
        return issues
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        issues.append('NON_UTF8_PUBLIC_CONTENT')
    else:
        if LIVE_ID.search(text):
            issues.append('LIVE_PRIVATE_FILE_IDENTIFIER')
    return issues


from peos_distribution import distribution_errors, load_packages, registered_archive_errors


def publication_errors(root, excluded_original_sha256=()):
    root = Path(root)
    issues = []
    try:
        packages = load_packages(root)
    except (ValueError, KeyError, TypeError):
        packages = {}
    for path in files(root):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            issues.append(relative + ':SYMLINK')
            continue
        data = path.read_bytes()
        if relative in packages:
            issues.extend(registered_archive_errors(relative, data, packages[relative], excluded_original_sha256))
        else:
            issues.extend(relative + ':' + code for code in
                          forbidden_file(relative, data, excluded_original_sha256))
    return issues


def manifest_rows(root):
    root = Path(root)
    entries = []
    for path in files(root):
        name = path.relative_to(root).as_posix()
        if name != 'PACKAGE_MANIFEST.txt':
            data = path.read_bytes()
            entries.append((name, digest(data), len(data)))
    return entries


def write_manifest(root):
    root = Path(root)
    names = {p.relative_to(root).as_posix() for p in files(root)}
    names.update({'DIRECTORY_AND_FILE_LIST.txt', 'PACKAGE_MANIFEST.txt'})
    (root / 'DIRECTORY_AND_FILE_LIST.txt').write_text(
        'PEOS_REV0.336_20261231 public tree (Git metadata excluded)\n\n'
        + '\n'.join(sorted(names)) + '\n', encoding='utf-8')
    entries = manifest_rows(root)
    text = ('PEOS_PUBLIC_PACKAGE_MANIFEST_V1\n'
            'TARGET_REVISION: rev0.336\n'
            'BUILD_ID: PEOS_REV0.336_20261231\n'
            'STATUS: ACCEPTED_BY_OWNER / SPECIFICATION_COMMAND_USES_OWNER_STANDING_POLICY\n'
            'PROJECT_LEVEL_CURRENT_REFERENCE: rev0.336\n'
            'ACCEPTED_BASELINE: PEOS_GITHUB_PACKAGE_rev0.335.zip\n'
            'DETAILED_REFERENCE: rev0.336\n'
            'PUBLICATION_SCOPE: SPECIFICATIONS_CODE_SYNTHETIC_TESTS_WITHOUT_RAW_CONVERSATIONS_OR_IMAGES\n'
            'PRIVATE_SOURCE_VALIDATION: NOT_PERFORMED_BY_PUBLIC_VALIDATOR\n'
            f'FILE_COUNT_EXCLUDING_MANIFEST: {len(entries)}\n\nFILES:\n')
    text += ''.join(f'{sha} {size} {name}\n' for name, sha, size in entries)
    (root / 'PACKAGE_MANIFEST.txt').write_text(text, encoding='utf-8')


def manifest_errors(root):
    root = Path(root)
    path = root / 'PACKAGE_MANIFEST.txt'
    if not path.is_file():
        return ['MISSING_PUBLIC_MANIFEST']
    text = path.read_text(encoding='utf-8')
    if not text.startswith('PEOS_PUBLIC_PACKAGE_MANIFEST_V1\n'):
        return ['NOT_A_PUBLIC_MANIFEST']
    try:
        count = int(re.search(r'^FILE_COUNT_EXCLUDING_MANIFEST: (\d+)$', text, re.M)[1])
        entries = {}
        for row in text.split('\nFILES:\n', 1)[1].splitlines():
            match = re.fullmatch(r'([0-9a-f]{64}) (\d+) (.+)', row)
            if not match or match[3] in entries:
                return ['INVALID_OR_DUPLICATE_MANIFEST_ROW']
            entries[match[3]] = (match[1], int(match[2]))
    except (IndexError, TypeError, ValueError):
        return ['INVALID_PUBLIC_MANIFEST_HEADER']
    actual = {name: (sha, size) for name, sha, size in manifest_rows(root)}
    errors = []
    if count != len(entries) or entries != actual:
        errors.append('PUBLIC_MANIFEST_BYTES_OR_PATHS_DIFFER')
    expected = {p.relative_to(root).as_posix() for p in files(root)}
    listing = (root / 'DIRECTORY_AND_FILE_LIST.txt').read_text().split('\n\n', 1)[1].splitlines()
    if len(listing) != len(set(listing)) or set(listing) != expected:
        errors.append('PUBLIC_DIRECTORY_LIST_DIFFERS')
    return errors


def specification_errors(root):
    root = Path(root)
    errors = []
    provenance = json.loads((root / 'admin/PUBLIC_EXPORT_PROVENANCE_rev0.336.json').read_text())
    for item in provenance['canonical_documents']:
        path = root / item['path']
        if not path.is_file() or digest(path.read_bytes()) != item['source_sha256']:
            errors.append('CANON_BYTES_DIFFER:' + item['path'])
    ids, owners = [], {}
    for owner in OWNERS:
        text = (root / f'prompt/PEOS_CURRENT_{owner}_JP.md').read_text()
        if '- 文書revision: `rev0.336`' not in text:
            errors.append('CURRENT_DOCUMENT_REVISION:' + owner)
        for block in re.split(r'(?=^### )', text, flags=re.M):
            match = re.search(r'^- RULE_ID: `([^`]+)`', block, re.M)
            if match:
                ids.append(match[1]); owners[match[1]] = owner
    if len(ids) != 444 or len(set(ids)) != 444:
        errors.append('444_UNIQUE_RULES_REQUIRED')
    registry = (root / 'admin/RULE_OWNERSHIP_REGISTRY.yaml').read_text()
    if not all(line in registry.splitlines() for line in ('revision: rev0.336', 'current_project_canon: rev0.336', 'accepted_baseline: rev0.335', 'rule_count: 444')):
        errors.append('RULE_REGISTRY_AUTHORITY_OR_COUNT_DIFFERS')
    pairs = re.findall(r'^- RULE_ID: (\S+)\n  OWNER: (\S+)', registry, re.M)
    if len(pairs) != 444 or dict(pairs) != owners:
        errors.append('RULE_OWNER_REGISTRY_DIFFERS')
    inherited = set()
    for owner in OWNERS:
        old = (root / f'history/rev0.335/prompt/PEOS_CURRENT_{owner}_JP.md').read_text()
        inherited.update(re.findall(r'^- RULE_ID: `([^`]+)`', old, re.M))
    if len(inherited) != 444 or inherited != set(ids):
        errors.append('INHERITED_RULE_LOSS_OR_UNDECLARED_ADDITION')
    # Old trace documents are immutable lineage; current bindings are checked
    # by next_spec_errors against the declared, hash-bound rev0.336 delta.
    expected_counts = {'REV0.314': 91, 'REV0.315': 18, 'REV0.316': 25, 'REV0.317': 15, 'REV0.318': 26, 'REV0.319': 28, 'REV0.320': 9, 'REV0.321': 16, 'REV0.322': 17, 'REV0.323': 18, 'REV0.324': 20, 'REV0.325': 17, 'REV0.326': 25, 'REV0.327': 22, 'REV0.328': 32, 'REV0.329': 33, 'REV0.330': 28, 'REV0.331': 27, 'REV0.332': 29, 'REV0.333': 27, 'REV0.334': 33, 'REV0.335': 25}
    for name, count in expected_counts.items():
        value = json.loads((root / ('admin/' + name + '_REQUIREMENT_TRACEABILITY.json')).read_text())
        items = value['requirements']
        if value.get('requirement_count') != count or len(items) != count or len({x['id'] for x in items}) != count:
            errors.append('HISTORICAL_REQUIREMENT_COUNT:' + name)
        for item in items:
            rid = item.get('rule_id')
            if rid is not None and owners.get(rid) != item['owner']:
                errors.append('HISTORICAL_RULE_OWNER:' + name + ':' + item['id'])
            if item.get('disposition') == 'UNADOPTED_PROPOSAL' and not (root / item['proposal_document']).is_file():
                errors.append('UNADOPTED_PROPOSAL_DOCUMENT_MISSING')
    if any('.REV316.PRAG_004' in rid for rid in ids):
        errors.append('UNADOPTED_PROPOSAL_PROMOTED')
    readme = (root / 'README.md').read_text()
    if '## インストールマニュアル\n' not in readme:
        errors.append('INSTALL_MANUAL_MISSING')
    else:
        before, manual = readme.split('## インストールマニュアル\n', 1)
        if '## 公開範囲' not in before or '## 検証' not in before:
            errors.append('README_OVERVIEW_BEFORE_INSTALL_REQUIRED')
        if len(re.findall(r'^\| `prompt` \| `PEOS_CURRENT_[^`]+` \|$', manual, re.M)) != 5:
            errors.append('EXACTLY_FIVE_INSTALL_ATTACHMENTS')
        if 'ユーザー名：〈呼んでほしいユーザー名〉' not in manual or 'お母さん' in manual:
            errors.append('GENERIC_USER_NAME_REQUIRED')
    errors.extend(release_acceptance_errors(root))
    history = root / 'history'
    if sorted(p.name for p in history.iterdir()) != ['rev0.335']:
        errors.append('HISTORY_MUST_HAVE_EXACTLY_ONE_PREDECESSOR')
    for p in history.rglob('history'):
        errors.append('NESTED_HISTORY:' + p.relative_to(root).as_posix())
    policy = json.loads((root / 'admin/HISTORY_RETENTION_POLICY.json').read_text())
    expected_history = ['rev0.335']
    if (policy.get('target_revision') != 'rev0.336'
            or policy.get('retained_previous_version_count') != 1
            or policy.get('retained_previous_versions') != expected_history
            or set(policy.get('snapshots', {})) != set(expected_history)):
        errors.append('HISTORY_POLICY_SCOPE_DIFFERS')
    snapshot = json.loads((root / 'history/rev0.335/admin/REV0.335_OWNER_ACCEPTANCE.json').read_text())
    expected_snapshot = {p.relative_to(root / 'history/rev0.335').as_posix(): digest(p.read_bytes())
                         for p in (root / 'history/rev0.335/prompt').glob('*.md')}
    saved = policy['snapshots']['rev0.335']
    if (snapshot.get('five_canon_sha256') != expected_snapshot or saved.get('canons') != expected_snapshot
            or saved.get('source_archive_sha256') != '8f2ceb2d2665961a809e109d5980cc0bdc93417e456aff450c61133a7cf5a331'
            or digest((root / 'history/rev0.335/admin/REV0.335_OWNER_ACCEPTANCE.json').read_bytes()) != '4b99b3618a2c6bf791775c8d677803fe8843b3346604d4bac816284174734855'):
        errors.append('PREVIOUS_ACCEPTANCE_CANON_BINDING_DIFFERS')
    for value in policy['snapshots'].values():
        for name, sha in value['canons'].items():
            if digest((root / value['path'] / name).read_bytes()) != sha:
                errors.append('HISTORICAL_CANON_HASH:' + value['path'] + '/' + name)
    return errors


def release_acceptance_errors(root):
    """Check this recorded owner decision, not authenticate future user input.

    An accepted flag, successful test or PR alone never supplies acceptance.
    The recorded decision binds the five canons and public restore together.
    """
    root = Path(root)
    name = 'admin/REV0.336_OWNER_ACCEPTANCE.json'
    try:
        record = json.loads((root / name).read_text())
        restore = json.loads((root / 'runtime/PEOS_SESSION_RESTORE_rev0.336.json').read_text())
    except (OSError, ValueError):
        return ['OWNER_ACCEPTANCE_RECORD_MISSING_OR_INVALID']
    if (not isinstance(record, dict) or record.get('revision') != 'rev0.336'
            or record.get('status') != 'ACCEPTED_BY_OWNER'
            or record.get('source_class') != 'OWNER_EXPLICIT_INSTRUCTION'
            or record.get('basis') != 'OWNER_STANDING_INSTRUCTION_AND_CURRENT_SPECIFICATION_COMMAND'
            or record.get('accepted_candidate_id') != 'PEOS_REV0.336_20261231'
            or record.get('self_acceptance') is not False):
        return ['OWNER_ACCEPTANCE_BASIS_DIFFERS']
    errors = []
    expected = {f'prompt/PEOS_CURRENT_{owner}_JP.md' for owner in OWNERS}
    binding = record.get('five_canon_sha256')
    if (not isinstance(binding, dict) or set(binding) != expected
            or any(not (root / path).is_file() or digest((root / path).read_bytes()) != value
                   for path, value in binding.items())):
        errors.append('OWNER_ACCEPTANCE_CANON_BINDING_DIFFERS')
    if (restore.get('candidate_revision') != 'rev0.336'
            or restore.get('candidate_id') != record['accepted_candidate_id']
            or restore.get('candidate_accepted') is not True
            or restore.get('release_accepted') is not True
            or restore.get('acceptance_record') != name
            or restore.get('release_acceptance_basis') != 'OWNER_STANDING_INSTRUCTION_AND_CURRENT_SPECIFICATION_COMMAND'
            or restore.get('authority') != record.get('authority')):
        errors.append('OWNER_ACCEPTANCE_RESTORE_DIFFERS')
    if (record.get('live_model_acceptance') != 'NOT_PERFORMED'
            or record.get('live_connections_created') is not False
            or record.get('native_memory_write_claimed') is not False):
        errors.append('OWNER_ACCEPTANCE_OVERCLAIMS_LIVE_STATE')
    if (record.get('previous_accepted_revision') != 'rev0.335'
            or record.get('previous_public_archive_sha256') !=
            '8f2ceb2d2665961a809e109d5980cc0bdc93417e456aff450c61133a7cf5a331'):
        errors.append('OWNER_ACCEPTANCE_PREDECESSOR_DIFFERS')
    policy = dict(scope='FULL_AUTHENTICATED_HOST', warm_reuse='SAME_RECEIVE_VERIFIED_ONLY',
                  lightweight_pending='PREBOUND_SEPARATE_TICKET',
                  integrated_ticket='OPT_IN_BOUND_HOST', compact_ledger='SINGLE_GZIP',
                  initial_output_wait_ms=2800, retry='POLL_SAME_EXECUTION', completion_notification='EXPERIMENT_ONLY',
                  latency_target_met=False)
    for filename in ('admin/REV0.336_STATUS.json', 'admin/PEOS_REV0.336_PUBLIC_METADATA.json'):
        value = json.loads((root / filename).read_text())
        declared = value.get('checkpoint_optimization')
        if declared != policy or declared['latency_target_met'] is not False:
            errors.append('CHECKPOINT_POLICY_DIFFERS:' + filename)
        if (value.get('release_accepted') is not True or value.get('status') != 'ACCEPTED_BY_OWNER'
                or value.get('acceptance_record') != name or value.get('authority') != record.get('authority')):
            errors.append('OWNER_ACCEPTANCE_METADATA_DIFFERS:' + filename)
    return errors

def authority_errors(root):
    root = Path(root)
    restore = json.loads((root / 'runtime/PEOS_SESSION_RESTORE_rev0.336.json').read_text())
    value = restore['authority']
    expected = ('rev0.336', 'PEOS_GITHUB_PACKAGE_rev0.335.zip', 'rev0.336')
    errors = []
    if tuple(value[k] for k in ('current_canon', 'accepted_baseline', 'detailed_reference')) != expected:
        errors.append('CURRENT_AUTHORITY_DIFFERS')
    if (restore.get('source_sync_receipt') is not None or restore.get('current_turn_receipt') is not None
            or restore.get('replay_actions') != [] or restore.get('runtime_ready')
            or restore.get('preprocessing', {}).get('ledger_library_file_id') is not None
            or restore.get('mail_states') or restore.get('job_priorities') or restore.get('corrections')):
        errors.append('PRIVATE_OR_LIVE_STATE_IN_PUBLIC_RESTORE')
    return errors


def validate(root, *, check_manifest=True):
    root = Path(root)
    provenance = json.loads((root / 'admin/PUBLIC_EXPORT_PROVENANCE_rev0.336.json').read_text())
    from peos_next_spec_validation import next_spec_errors
    from peos_download_links import download_link_errors
    return (download_link_errors(root) + next_spec_errors(root) + publication_errors(root, set(provenance['excluded_original_sha256']))
            + distribution_errors(root)
            + (manifest_errors(root) if check_manifest else [])
            + specification_errors(root) + authority_errors(root))
