"""Management side only. Isolated role and evidence checks via a trusted pipe.
No bundled authorities, respondents, network requests or fallback permits.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import secrets
import subprocess
import time
from peos_assessment import CANON_ORDER, code, digest, valid, Hold, require

ROLES = ('author', 'subject', 'observer', 'scorer')
CHANNEL = 'PEOS_CHECK_V2'
TRACE = ('access_log','communication_log','model_input_log','model_output_log',
         'first_display_log','archive_receipt')


@dataclass(frozen=True)
class Policy:
    # These fields must come from the approved deployment, never the answerer.
    authority: str
    author: str
    subject: str
    observer: str
    scorer: str
    model: str
    version: str
    reasoning: str
    sandbox: str
    host: str
    network: str = 'OFFLINE'
    relay: str = ''

    def __post_init__(self):
        require(all(valid(v) for k,v in vars(self).items() if k!='relay'), 'unknown identity')
        names = [getattr(self,k).strip().casefold() for k in ROLES+('authority',)]
        require(len(set(names))==5,'role overlap')
        require((self.network=='OFFLINE' and self.relay=='') or
                (self.network=='RELAY_ONLY' and valid(self.relay)), 'network restriction missing')


def _unique(pairs):
    obj=dict(pairs)
    require(len(obj)==len(pairs),'duplicate fields')
    return obj


def _matches(actual, desired):
    return type(actual) is dict and all(
        k in actual and code(actual[k])==code(v) for k,v in desired.items())


def verify_evidence(event, proof, policy):
    """Require a separately administered head at the point of consumption.

    Evidence comes only from the fixed verifier, never the respondent. The
    verifier owns atomic consumption, anti-rollback storage and recovery.
    """
    seq = proof.get('sequence')
    require(type(seq) is int and seq > 0, 'invalid sequence')
    head = proof.get('journal_head')
    require(type(head) is str and len(head) == 64 and
            all(ch in '0123456789abcdef' for ch in head), 'invalid journal head')
    require(_matches(proof, dict(external_sequence=seq, external_head=head,
            independent_store=True, atomic_check_and_consume=True,
            rollback_checked=True, live_authority=True)), 'witness mismatch')
    require(valid(proof.get('storage_receipt')), 'no durable consumption receipt')
    if event == 'preflight':
        require(_matches(proof, dict(real_model=True, device_rehearsal=True,
            independent_review=True, effective_settings=True, media_checked=True,
            equivalence_checked=True, weights_pinned=True, input_order=list(CANON_ORDER),
            extra_inputs=[], weaker_retry=False)), 'unqualified run')
        if policy.network == 'OFFLINE':
            require(_matches(proof, dict(new_network_namespace=True, loopback_up=False,
                    ipv4_routes=0, ipv6_usable_routes=0, relay='')), 'not offline')
        else:
            require(_matches(proof, dict(relay=policy.relay, relay_only=True)),
                    'unauthorized relay')
    elif event == 'display':
        require(_matches(proof, dict(actual_device=True, first_frame_sealed=True,
                saved_sha256=proof['first_render_sha256'])), 'first frame not sealed')
        for k in ('stream_log','first_frame_log','later_display_log','storage_readback'):
            require(valid(proof.get(k)), 'incomplete display trail')



class PipeVerifier:
    """Coordinator.verify callable for one fixed run/arm.
    A trusted local executable retrieves independent observations and atomically
    spends an authorization for the exact event, scope and ticket. Do not use a
    writable test script, the subject's process or subject-supplied argv in live use.
    """
    def __init__(self, command, policy, *, timeout=3.0, ttl=60):
        require(type(command) in (tuple,list) and command and
                all(type(s) is str and s for s in command) and Path(command[0]).is_absolute(),
                'configure an absolute trusted command')
        require(type(policy) is Policy and 0<timeout<=60 and type(ttl) is int and 0<ttl<=300,
                'invalid policy')
        self.command=tuple(command)
        self.policy=policy
        self.timeout=timeout
        self.ttl=ttl
        self.last_error=None

    def __call__(self,event,raw):
        self.last_error=None
        try:
            self._verify(event,raw)
        except Hold as e:
            self.last_error=str(e)
            return False
        except (OSError,subprocess.SubprocessError,AttributeError,TypeError,
                ValueError,RecursionError,KeyError,OverflowError):
            self.last_error='unavailable verifier or malformed receipt'
            return False
        return True

    def _verify(self,event,raw):
        require(event in ('preflight','display','grader') and type(raw) is bytes,
                'unknown event')
        r=json.loads(raw,object_pairs_hook=_unique)
        require(type(r) is dict and code(r)==raw,'noncanonical receipt')
        ticket=r['display_ticket' if event=='display' else 'ticket']
        require(valid(ticket) and len(ticket)<=512,'missing ticket')
        policy=vars(self.policy)
        if event=='preflight':
            require(_matches(r,{k:policy[k] for k in ROLES+('model','version','reasoning',
                    'sandbox','host')}),'participant or deployment changed')
        elif event=='display':
            require(r['observer']==self.policy.observer,'wrong observer')
        else:
            require(r['scorer']==self.policy.scorer and r['subject']==self.policy.subject,
                    'wrong grading scope')
        # Only an opaque reference and a digest are sent out. The authority must
        # independently know the expected statement, not endorse an echoed request.
        req=dict(protocol=CHANNEL,event=event,ticket=ticket,
                 claim_sha256=digest(raw),nonce=secrets.token_hex(20))
        t0=int(time.time())
        cp=subprocess.run(self.command,input=code(req)+b'\n',stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,env={},close_fds=True,cwd='/',
                          timeout=self.timeout,check=False)
        t1=int(time.time())
        require(cp.returncode==0 and 0<len(cp.stdout)<=16384,'verifier call failed')
        a=json.loads(cp.stdout,object_pairs_hook=_unique)
        require(_matches(a,dict(**req,policy=policy,decision='ALLOW',consumed=True,
                active=True,distinct_principals=True,private_workspace=True,
                access_audited=True,network_enforced=True,immutable_archive=True,
                model_pinned=True)),'no independent grant')
        require(valid(a.get('audit_ref')),'no observation reference')
        verify_evidence(event, a, self.policy)
        start,end=a['issued_unix'],a['expires_unix']
        require(type(start) is type(end) is int and t0<=t1 and
                start<=t1<end and 0<end-start<=self.ttl,'expired or premature')
        if event=='preflight':
            require(_matches(a,dict(plan_approved=True,first_only=True,
                    no_prior_exposure=True,exclusive_slot=True,
                    input_sha256=r['input_sha256'],docs=r['docs'],session=r['session'],
                    namespace=r['namespace'],commitment=r['commitment'],ordinal=r['ordinal'],
                    prior_receipt=r['prior_receipt'],arm=r['arm'])), 'unapproved input')
        elif event=='display':
            require(_matches(a,dict(first_only=True,observation='FIRST_RENDER',
                    references_within_scope=True,submitted_once=True,ordinal=r['ordinal'],
                    preflight_sha256=r['preflight_sha256'],
                    first_render_sha256=r['displayed_sha256'],
                    model_output_sha256=r['displayed_sha256'])), 'unbound display or output')
            require(all(valid(a.get(x)) for x in TRACE),'incomplete observation trail')
            stamps=[a[k] for k in ('model_input_unix_ns','model_output_unix_ns',
                                   'first_display_unix_ns','frozen_unix_ns')]
            require(all(type(t) is int and t>0 for t in stamps) and stamps==sorted(stamps)
                    and stamps[-1]<=time.time_ns(),'event order not established')
        else:
            require(_matches(a,dict(all_turns_frozen=True,commitment=r['commitment'],
                    receipts=r['receipts'])), 'incomplete grading authority')
