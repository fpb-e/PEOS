"""Project visible replies onto immutable input turns. No access to a chat service."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

SOURCES = {'FULL': 'VISIBLE_CONVERSATION_FINAL', 'EXCERPT': 'VERIFIED_FINAL_EXCERPT'}
STATES = ('FULL', 'EXCERPT', 'SOURCE_GAP', 'PENDING_ENDPOINT')


def is_observation(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+09:00', value):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() == timedelta(hours=9)
    except ValueError:
        return False


def turn_key(row):
    number = row.get('ledger_seq', row.get('seq'))
    if number is not None and (type(number) is not int or number < 1):
        raise ValueError('invalid sequence')
    identity = row.get('conversation_id'), number, row.get('turn_id')
    if any(not isinstance(value, str) or not value for value in (identity[0], identity[2])):
        raise ValueError('conversation and turn IDs required')
    return identity


def visible_reply(turn, body, captured_at, *, status='FULL'):
    """Only call after the host has observed a confirmed final or verified excerpt."""
    conversation, number, turn_id = turn_key(turn)
    if not is_observation(captured_at) or not isinstance(body, str) or not body.strip():
        raise ValueError('confirmed text and acquisition time required')
    return dict(conversation_id=conversation, in_reply_to_ledger_seq=number,
                in_reply_to_turn_id=turn_id, status=status, source=SOURCES[status],
                captured_at_jst=captured_at, assistant_verbatim=body,
                sha256_utf8=sha256(body.encode('utf-8')).hexdigest())


def checked_target(reply, originals, conversation):
    if not isinstance(reply, dict):
        return None, 'UNRECORDED'
    target = (reply.get('conversation_id'), reply.get('in_reply_to_ledger_seq'),
              reply.get('in_reply_to_turn_id'))
    if (not isinstance(target[0], str) or target[0] != conversation or not isinstance(target[2], str)
            or (target[1] is not None and type(target[1]) is not int)
            or target not in originals):
        return None, 'MISBOUND'
    status = reply.get('status')
    if (not isinstance(status, str) or status not in SOURCES
            or reply.get('source') != SOURCES[status]
            or reply.get('channel', 'final') != 'final'):
        return None, 'UNCONFIRMED_SOURCE'
    body = reply.get('assistant_verbatim')
    if not isinstance(body, str) or not body.strip():
        return None, 'UNRECORDED'
    if sha256(body.encode('utf-8')).hexdigest() != reply.get('sha256_utf8'):
        return None, 'DIGEST_MISMATCH'
    if not is_observation(reply.get('captured_at_jst')):
        return None, 'NO_ACQUISITION_TIME'
    return target, None


def project(rows, conversation, *, supplements=(), pending=None):
    """Replay in order. A supplement can close an archived endpoint without editing it."""
    originals = {}
    by_id = set()
    by_number = set()
    conflicts = defaultdict(dict)
    issues = []
    evidence = defaultdict(dict)
    images = []
    def accept(reply, source):
        target, issue = checked_target(reply, originals, conversation)
        if issue:
            issues.append({'source':source, 'reason':issue})
            return
        choices = evidence[target]
        ident = (reply['status'], reply['sha256_utf8'])
        choices.setdefault(ident, reply)
        full = {key:r for key,r in choices.items() if key[0]=='FULL'}
        if len(full) > 1:
            conflicts[target] = full

    for row in rows:
        if row.get('conversation_id') != conversation or row.get('record_type','turn_time') != 'turn_time':
            continue
        key = turn_key(row)
        if key in originals and originals[key] == row:
            continue
        if key[2] in by_id or (key[1] is not None and key[1] in by_number):
            raise ValueError('duplicate or ambiguous original turn')
        if 'previous_assistant_final' in row:
            accept(row['previous_assistant_final'], key[2])
        for amendment in row.get('assistant_final_supplements', []):
            accept(amendment, key[2])
        originals[key] = row
        by_id.add(key[2])
        by_number.add(key[1])
        images.extend(x['sha256'] for x in row.get('attachments', []) if x.get('sha256'))
    for reply in supplements:
        accept(reply, 'SUPPLEMENT')
    if pending is not None and (not originals or pending != next(reversed(originals))):
        raise ValueError('only the actual endpoint may remain pending')
    turns = []
    for key,row in originals.items():
        observed = row.get('user_turn_observed_at_jst',row.get('observed_at_jst'))
        found = list(evidence[key].values())
        full = [r for r in found if r['status']=='FULL']
        if key in conflicts:
            issues.append({'source':key[2], 'reason':'CONFLICT'})
            found = []
        status = 'PENDING_ENDPOINT' if key == pending and key not in conflicts else 'SOURCE_GAP'
        if found:
            status = 'FULL' if full else 'EXCERPT'
        turns.append(dict(turn_id=key[2],ledger_seq=key[1],status=status,
                          user_verbatim=row.get('user_verbatim',row.get('body_verbatim')),
                          observed=observed if is_observation(observed) else None,
                          responses=found, attachments=row.get('attachments', []),
                          commentary=row.get('assistant_commentary',[])))
    counts = Counter(t['status'] for t in turns)
    closed = len(turns)-counts['PENDING_ENDPOINT']
    streak = 0
    for t in reversed(turns[:closed]):
        if t['status'] != 'FULL':
            break
        streak += 1
    return dict(turns=turns, counts={x:counts[x] for x in STATES}, total=len(turns),
                closed=closed, full_rate=counts['FULL']/closed if closed else None,
                trailing_full=streak, missing_clocks=sum(t['observed'] is None for t in turns),
                image_references=len(images), unique_images=len(set(images)), issues=issues,
                quarantine=[dict(turn_id=k[2], candidates=list(v.values())) for k,v in conflicts.items()])


def attachment_for_append(rows, conversation, reply):
    """Handle a bad reply independently of the new observation, under the journal lock."""
    if reply is None:
        return {'previous_final_status':'UNRECORDED'}
    pool = [row for row in rows if row.get('conversation_id') == conversation]
    key, reason = checked_target(reply, {turn_key(row) for row in pool}, conversation)
    if reason:
        return {'previous_final_status':reason}
    prior = project(pool, conversation)
    target = next(t for t in prior['turns'] if t['turn_id'] == key[2])
    known = target['responses'] + [r for item in prior['quarantine']
                                   if item['turn_id']==key[2] for r in item['candidates']]
    if any((r['sha256_utf8'],r['status']) == (reply['sha256_utf8'],reply['status']) for r in known):
        return {'previous_final_status':'DUPLICATE'}
    conflicting = reply['status']=='FULL' and any(r['status']=='FULL' for r in known)
    return {'previous_final_status':'CONFLICT' if conflicting else reply['status'],
            'previous_assistant_final':reply}


def correction_index(turns, links):
    """Index a source pair, the correction/reply pair, and later applications both ways."""
    known = {turn['turn_id']:turn for turn in turns}
    result = {'by_turn':defaultdict(list), 'by_link':{}}
    for link in links:
        label = link['id']
        if label in result['by_link']:
            raise ValueError('duplicate link')
        members = [link['original'],link['followup'],*link.get('affected',[]),*link.get('later',[])]
        for ref in members:
            source = known[ref['turn_id']]
            if any(source.get(k)!=ref[k] for k in ('user_seq','response_event_seq','ledger_seq') if k in ref):
                raise ValueError('mismatched event or ledger number')
            result['by_turn'][ref['turn_id']].append(label)
        result['by_link'][label] = dict(link, correction=link['relation'] in {
            'ADDRESS_CORRECTION','TEXT_CORRECTION','FACT_CORRECTION','SCOPE_CORRECTION','PROCESS_CORRECTION'})
    return result


def retention(observations):
    remaining = 4
    regressions = []
    seen = {}
    for obs in observations:
        key = obs['turn_id']
        if key in seen:
            if obs != seen[key]:
                raise ValueError('observation conflict')
            continue
        seen[key] = obs
        if obs['result'] not in ('PASS','FAIL','NO_OPPORTUNITY','UNVERIFIED'):
            raise ValueError('unknown verdict')
        if obs['result']=='FAIL':
            regressions.append(key)
        elif obs['result']=='PASS' and obs.get('confirmed_full') is True and remaining:
            remaining -= 1
    return dict(remaining=remaining,regressions=regressions,
                status='FAIL' if regressions else 'UNVERIFIED' if remaining else 'PASS')


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Report per-conversation coverage from a bound journal.')
    parser.add_argument('ledger', type=Path)
    parser.add_argument('conversation')
    parser.add_argument('--supplements',type=Path)
    parser.add_argument('--pending-turn')
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.ledger.read_bytes().splitlines()]
    pending = None
    if args.pending_turn:
        selected = [turn_key(r) for r in rows if r.get('conversation_id')==args.conversation
                    and r.get('turn_id')==args.pending_turn]
        if len(selected)!=1:
            parser.error('endpoint is not unique')
        pending = selected[0]
    items = json.loads(args.supplements.read_bytes()) if args.supplements else []
    print(json.dumps(project(rows,args.conversation,supplements=items,pending=pending),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
