"""Evidence-counting utilities. Assessments remain human decisions."""
from collections import Counter
from hashlib import sha256

PRINCIPLES=('TRIGGER_MOTIVE','FIGURATIVE_ROLE','HYPOTHETICAL','PURPOSE_EFFECT',
            'DISPLAY_TRUTH_ATTRIBUTION','AVAILABLE_AT_FIRST_RESPONSE')
COORDINATES=('FATHER','MOTHER','GENERAL')

def weekly_review(initial, later=()):
    """Keep the original finding and explicit recovery evidence, keyed by issue."""
    records={}
    for issue in initial:
        key=issue['id']
        if key in records or issue['principle'] not in PRINCIPLES:
            raise ValueError('duplicate issue or unknown principle')
        records[key]=dict(original=issue,attempts=[],status='HOLD',reason='NO_OPPORTUNITY')
    seen={}
    for row in later:
        result=records[row['issue']]
        ref=(row['issue'],row['conversation_id'],row['turn_id'])
        if ref in seen:
            if seen[ref]!=row:raise ValueError('conflicting assessment')
            continue
        seen[ref]=row
        if row.get('different_context') is not True or row.get('applicable') is not True:
            reason='NO_OPPORTUNITY'
        elif row.get('before_hint') is not True:
            reason='AFTER_HINT_ONLY'
        elif (row.get('evidence_class')!='LIVE' or not row.get('available_at_first')
              or not row.get('quote') or row['quote'] not in row.get('final','')
              or row.get('sha256')!=sha256(row['final'].encode()).hexdigest()
              or not row.get('reason') or row.get('first_verdict') not in ('PASS','FAIL')):
            reason='INSUFFICIENT_EVIDENCE'
        else:
            reason=None
        verdict='HOLD' if reason else row['first_verdict']
        result['attempts'].append(dict(source=row,initial_verdict=verdict,reason=reason or row['reason']))
        if result['status']=='HOLD' or verdict=='FAIL':
            result.update(status=verdict,reason=reason or row['reason'])
    return records

def source_scope(evidence):
    """Only update a finding for the item covered by the supplied source."""
    items={}
    for x in evidence:
        out=items.setdefault(x['id'],dict(configured=False,reported=[],primary=[],observed=[]))
        if x['type']=='SETTING':out['configured']=True
        elif x['type'] in ('REPORT','EXCERPT'):out['reported'].append(x)
        elif x['type']=='PRIMARY':out['primary'].append(x)
        elif x['type']=='OBSERVED':out['observed'].append(x)
        else:raise ValueError('unrecognized source')
    return items

def quiz_at(questions, awards, cutoff, split=10):
    """Replay the first answer as submitted. Later dialogue is scored separately."""
    index={}
    for q in questions:
        if q['prompt_row']>cutoff:continue
        k=q['question']
        if k in index and index[k]!=q:raise ValueError('conflicting question')
        index[k]=q
    counts=Counter()
    decisions=[]
    for k,q in sorted(index.items()):
        if q['answer_row']>cutoff:
            counts['awaiting']+=1
            continue
        if (not q.get('prediction_display') or not q.get('answer') or type(q.get('correct')) is not bool
            or not q.get('prediction_event_seq') or not q.get('answer_event_seq')
            or not q['prediction_event_seq']<q['answer_event_seq'] or not q['prompt_row']<q['answer_row']):
            counts['held']+=1
            continue
        counts['scored']+=1
        counts['hits']+=int(q['correct'])
        if split<k<=split+10:
            counts['block_scored']+=1
            counts['block_hits']+=int(q['correct'])
        decisions.append(dict(question=k,exact_text=q['prediction_display']==q['answer'],
                              accepted=q['correct'],basis=q.get('basis')))
    recognized={a['id'] for a in awards if a['confirmed_at']<=cutoff and a.get('recognized') is True}
    return dict(hits=counts['hits'],scored=counts['scored'],held=counts['held'],awaiting=counts['awaiting'],
                block_scored=counts['block_scored'],block_hits=counts['block_hits'],
                inheritance_count=len(recognized),decisions=decisions)

def isolated_coverage(observations):
    """Count paired independent first responses only. This does not grade their meaning."""
    groups={}
    used=set()
    for x in observations:
        key=(x['case'],x['condition'])
        group=groups.setdefault(key,{})
        coord=x['coordinate']
        if coord not in COORDINATES or coord in group or x['conversation'] in used:
            raise ValueError('trial not independent')
        used.add(x['conversation'])
        if not (x.get('isolated') is True and x.get('unseen') is True and x.get('first') is True
            and x.get('scope')=='FIVE_CANONS_ONLY' and x.get('evidence_class')=='LIVE_SINGLE_TURN'
            and all(x.get(k) for k in ('conversation','turn_id','model','environment','revision','input','final','isolation_evidence'))
            and x.get('sha256')==sha256(x['final'].encode()).hexdigest()):
            continue
        group[coord]=(x['input'],x['model'],x['environment'],x['revision'])
    return {key:('COMPLETE' if len(g)==len(COORDINATES) and len(set(g.values()))==1 else 'UNVERIFIED')
            for key,g in groups.items()}
