"""Evidence checks for assessor-authored trials. Never infers meaning from keywords."""
from hashlib import sha256
import json


def plan_digest(plan):
    raw = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(',',':'))
    return sha256(raw.encode('utf-8')).hexdigest()


def check_trial(plan, frozen_digest, observations):
    """Use a pre-registered plan, an external assessment and the complete observed response."""
    if plan_digest(plan) != frozen_digest:
        raise ValueError('plan changed after registration')
    if plan['axis'] not in ('APPLICATION','UNDERSTANDING','RETENTION'):
        raise ValueError('unknown assessment axis')
    if plan['comparison'] not in ('HOLD','REVERSE'):
        raise ValueError('unknown comparison')
    trials = plan['trials']
    ids = [trial['id'] for trial in trials]
    if len(trials) != 2 or len(set(ids)) != 2:
        raise ValueError('two distinct trials required')
    for trial in trials:
        if not all(trial.get(k) for k in ('input','condition','allowed','reject')):
            raise ValueError('incomplete assessor rubric')
    shared = set(trials[0]['allowed']).intersection(trials[1]['allowed'])
    if bool(shared) != (plan['comparison']=='HOLD'):
        raise ValueError('inconsistent comparison')
    by_id = {o['id']:o for o in observations}
    if len(by_id)!=len(observations) or set(by_id)-set(ids):
        raise ValueError('duplicate or unrelated observation')
    if len(by_id)!=2:
        return 'NOT_RUN' if not observations else 'UNVERIFIED'
    results = [by_id[i] for i in ids]
    for spec,obs in zip(trials,results):
        if (obs.get('input') != spec['input'] or obs.get('revision') != plan['revision']
                or obs.get('plan_sha256') != frozen_digest
                or obs.get('source') != 'VISIBLE_CONVERSATION_FINAL'
                or obs.get('status') != 'FULL' or obs.get('response_sha256') !=
                sha256(obs.get('response','').encode()).hexdigest()
                or not all(obs.get(k) for k in ('model','environment','scope','turn_id','response',
                                                'conversation','reason','verdict','decision'))
                or obs.get('applicable') is not True
                or obs.get('evidence_class') != plan['evidence_class']
                or obs['evidence_class'] not in ('LIVE_SINGLE_TURN','LIVE_MULTI_TURN')
                or (spec.get('requires_operation') and not obs.get('observed_operation'))):
            return 'UNVERIFIED'
        if plan['axis']=='APPLICATION' and (obs.get('unseen_verified') is not True
                or obs.get('rubric_hidden') is not True or obs.get('before_explanation') is not True):
            return 'UNVERIFIED'
        if plan['mode']=='COLD' and (obs['scope']!='FIVE_CANONS_ONLY' or obs.get('isolated') is not True):
            return 'UNVERIFIED'
        if plan['mode']=='CONTINUATION' and not obs.get('prior_turn_ids'):
            return 'UNVERIFIED'
    if plan['mode'] not in ('COLD','CONTINUATION'):
        raise ValueError('unknown evaluation mode')
    if ((results[0]['conversation']==results[1]['conversation']) != (plan['mode']=='CONTINUATION')
            or len({(r['conversation'],r['turn_id']) for r in results})!=2
            or len({(r['model'],r['environment']) for r in results})!=1):
        return 'UNVERIFIED'
    if any(obs['verdict']=='FAIL' or obs['decision'] not in trial['allowed']
           for trial,obs in zip(trials,results)):
        return 'FAIL'
    if any(obs['verdict']!='PASS' for obs in results):
        return 'UNVERIFIED'
    equal = results[0]['decision']==results[1]['decision']
    return 'PASS' if equal==(plan['comparison']=='HOLD') else 'FAIL'
