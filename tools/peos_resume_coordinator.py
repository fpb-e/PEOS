"""Synthetic, cooperative multi-host recovery. No device transport is implemented.

One trusted authority owns one durable database. Client replicas never elect
their own replacement authority. A lease covers reservation only. An ambiguous
generation or handoff cannot be repeated by merely waiting for time to pass.
"""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import json, math, sqlite3, time, uuid

from peos_endpoint_resume import _bound
from peos_generation import review_confirmed
from peos_scoped_ledger import digest, encode
from peos_ordered_finals import enabled
from peos_ordered_resume import eligible


class Hold(RuntimeError):
    pass


def need(ok):
    if not ok:
        raise Hold('shared resume held')


def outcome(status,key=None):
    return dict(status=status,key=key)


class Broker:
    """Run inside one trusted service. Only job metadata and digests are stored."""
    def __init__(self,path,lease_seconds=30.0):
        self.path = Path(path).resolve()
        self.lease = float(lease_seconds)
        need(0 < self.lease and math.isfinite(self.lease))
        with sqlite3.connect(self.path, timeout=15) as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (k TEXT PRIMARY KEY, job TEXT NOT NULL)')
        db.close()

    @contextmanager
    def _job(self,key):
        db=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=15)
        try:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            raw=db.execute('SELECT job FROM jobs WHERE k=?',(key,)).fetchone()
            item=json.loads(raw[0]) if raw else {}
            if raw:need(item and item['key']==key)
            yield item
            if item and (not raw or raw[0]!=encode(item)):
                db.execute('INSERT INTO jobs VALUES(?,?) ON CONFLICT(k) DO UPDATE SET job=excluded.job',
                           (key,encode(item)))
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _owns(item,secret):
        return bool(item) and item['owner']==digest(secret)

    def status(self,key):
        with self._job(key) as item:
            return {k:v for k,v in item.items() if k!='owner'}

    def claim(self,key,identity,tid):
        with self._job(key) as item:
            now=time.time()
            if item:
                if item['identity']!=identity or item['tid']!=tid:
                    return outcome('HELD',key)
                if item['phase']=='DELIVERED':
                    return outcome('DONE',key)
                if item['phase']!='CLAIMED' or item['until']>now:
                    return outcome('BUSY' if item['phase'] in ('CLAIMED','STARTED') else 'HELD',key)
            secret=uuid.uuid4().hex
            generation=item.get('generation',0)+1
            item.update(key=key,identity=identity,tid=tid,phase='CLAIMED',until=now+self.lease,
                        owner=digest(secret),generation=generation)
            return dict(status='WON',key=key,token=secret,generation=generation)

    def start(self,key,secret):
        with self._job(key) as item:
            if not (self._owns(item,secret) and item['phase']=='CLAIMED' and time.time()<item['until']):
                return False
            item.update(phase='STARTED',until=None)
            return True

    def current(self,key,secret):
        with self._job(key) as item:
            return self._owns(item,secret) and item['phase']=='STARTED'

    def stage(self,key,secret,identity,proof,sha256):
        with self._job(key) as item:
            if not self._owns(item,secret) or item['identity']!=identity:
                return False
            if item['phase']=='STARTED':
                item.update(phase='PREPARED',proof=proof,sha256=sha256)
            return item['phase']=='PREPARED' and item['proof']==proof and item['sha256']==sha256

    def issue(self,key,proof,sha256):
        with self._job(key) as item:
            if (item.get('phase')!='PREPARED' or item['proof']!=proof or item['sha256']!=sha256):
                return False
            item.update(phase='IN_FLIGHT')
            return True

    def acknowledge(self,key,proof,receipt):
        with self._job(key) as item:
            if (item.get('phase') not in ('IN_FLIGHT','DELIVERED') or item['proof']!=proof
                    or type(receipt) is not dict or receipt!=dict(key=key,sha256=item['sha256'])):
                return False
            item.update(phase='DELIVERED',ack=digest(receipt))
            return True


def job_key(session,tid):
    b=session.binding
    # Neither a replica-local path nor a changing state digest defines a new operation.
    return digest(['ordered-resume-v1',b.purpose,b.principal,b.namespace,b.stable_id,session.cid,tid])


def access(session):
    grants=session.grants()
    need('coordinate_resume' in grants and enabled(session,grants))
    return grants


def intent(session):
    rights=access(session)
    data=eligible(session)
    if not data:return None
    a,s,grants,view,row=data
    need(rights==grants==access(session))
    key=job_key(session,a['tid'])
    pin=dict(key=key,tid=a['tid'],basis=digest(s),version=s['version'],head=s['head'],
             view=digest(view),row=digest(row),rights=digest(sorted(grants)),
             receipt=digest(a['receipt']),scope=session.key)
    return a,pin,rights


def _prepared(session,broker,key):
    """Require the host's actual local commit; a stale replica cannot release it."""
    rights=access(session)
    job=broker.status(key)
    tid=job['tid']
    need(key==job_key(session,tid))
    with session.transaction(readonly=True) as db:
        live=session.load(db)
        target=_bound(session,db,live,tid)
        sent=live['sent'][tid]
        r=sent['report']
        need(review_confirmed(live['mode'],r) and r.get('turn_token')==digest([session.key,tid]))
        pin=deepcopy(r['resume_pin'])
        secret=pin.pop('token')
        need(pin['key']==key and pin['scope']==session.key and pin['tid']==tid
             and pin['rights']==digest(sorted(rights)) and pin['row']==target['row_digest']
             and pin['version']==r['version'] and pin['view']==r['history_digest']
             and digest(pin)==job['identity'] and not live['paused'] and live['active'] is None
             and sent['observed'] is None and r['final_observation']=='PENDING'
             and live['version']==pin['version']+1 and target['history_seq']==len(live['history'])
             and digest([pin['head'],live['history'][-1]])==live['head'])
        # Recreate the read view before release, including late-arriving evidence.
        previous=deepcopy(live)
        previous['history'].pop()
        del previous['sent'][tid]
        previous.update(head=pin['head'],version=pin['version'])
        view=session.snapshot(previous,rights,sent['topic'],r['before'],db=db)
        need(digest(view)==pin['view'] and view['history_status']=='VERIFIED')
        session.runtime(live)
        if r.get('restore_binding') is not None:
            need(session.continuity is not None and
                 digest(session.continuity.prepare(tid,[sent['topic']]))==r['restore_binding'])
        if r.get('evidence_binding') is not None:
            need(session.evidence is not None and
                 digest(session.evidence(session.key,tid,sent['topic']))==r['evidence_binding'])
        need(access(session)==rights)
        return secret,digest(pin),digest(r),r['released_sha256'],r['prepared_response']


def recover_prepared(session,broker,key):
    try:
        secret,identity,proof,sha,_=_prepared(session,broker,key)
        need(broker.stage(key,secret,identity,proof,sha))
        return outcome('PREPARED',key)
    except Exception:
        return outcome('HELD',key)


def resume_once(session,broker,*,generator,inspect,reviewer=None,full=False,review_enabled=True):
    """Only the winning host can generate. This call never transmits text."""
    key=None
    try:
        pending=intent(session)
        if pending is None:return outcome('IDLE')
        a,pin,rights=pending
        key=pin['key']
        claim=broker.claim(key,digest(pin),a['tid'])
        if claim['status']!='WON':return outcome(claim['status'],key)
        secret=claim['token']
        now=intent(session)
        need(now is not None and now[1]==pin and now[2]==rights and broker.start(key,secret))
        used=set()
        failed=False
        def guard(name,fn):
            if fn is None:return None
            def run(*args,**kwargs):
                nonlocal failed
                need(not failed and name not in used)
                failed=True
                need(access(session)==rights and broker.current(key,secret))
                used.add(name)
                value=fn(*args,**kwargs)
                need(access(session)==rights and broker.current(key,secret))
                failed=False
                return value
            return run
        result=session.dispatch(a['tid'],a['question'],expected=pin['version'],topic=a['topic'],
            kind=a['kind'],task=a['task'],generator=guard('generate',generator),
            inspect=guard('inspect',inspect),reviewer=guard('review',reviewer),
            full=full,review_enabled=review_enabled,route=guard('route',lambda frame:frame),
            _resume_pin=dict(pin,token=secret))
        need(result is not None and result.get('pre_send_checked') is True and not failed)
        return recover_prepared(session,broker,key)
    except Exception:
        return outcome('HELD',key)


def _handoff(session,broker,key,sink,lookup):
    try:
        rights=access(session)
        job=broker.status(key)
        need(job.get('key')==key and job_key(session,job['tid'])==key)
        phase=job['phase']
        if phase=='DELIVERED':return outcome('DONE',key)
        need(phase==('IN_FLIGHT' if lookup else 'PREPARED'))
        _,_,proof,sha,body=_prepared(session,broker,key)
        if lookup:
            receipt=sink.lookup(key)
        else:
            need(broker.issue(key,proof,sha))
            # Validate again after taking the unique right to call the receiver.
            need(_prepared(session,broker,key)[2:]==(proof,sha,body) and access(session)==rights)
            receipt=sink.accept(key,body,sha)
        need(access(session)==rights and broker.acknowledge(key,proof,receipt))
        return outcome('DELIVERED',key)
    except Exception:
        return outcome('HELD',key)


def deliver_once(session,broker,key,sink):
    """The host supplies an authenticated receiver with durable acceptance by key."""
    return _handoff(session,broker,key,sink,False)


def reconcile_once(session,broker,key,sink):
    """A lost acknowledgement permits lookup only. Never repeat an uncertain send."""
    return _handoff(session,broker,key,sink,True)

# PEOS reference runtime. The host supplies permissions and durable storage.
