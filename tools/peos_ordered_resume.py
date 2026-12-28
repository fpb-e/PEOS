"""Host startup hook limited to the previous build's reproducible ordering hold.

Run before accepting user input on the serialized session host. Pure callbacks
only. A prepared result still requires delivery and separate final observation.
"""
from dataclasses import asdict
import json
from peos_ordered_finals import enabled
from peos_endpoint_resume import _require
from peos_scoped_ledger import digest
from peos_reply_evidence import turn_key


def eligible(session):
    """Return None for no eligible work. Raise on missing or contradictory evidence."""
    with session.transaction(readonly=True) as db:
        s = session.load(db)
        a = s['active']
        if (not a or s['paused'] or a.get('held') or a.get('blocked_frames')
                or not a.get('receipt') or a['tid'] in s['sent']):
            return None
        grants = session.grants()
        _require(enabled(session,grants), 'resume access')
        r = a['receipt']
        tid = a['tid']
        _require(r.get('local') is True and r.get('verified') and r.get('destination')==asdict(session.binding)
                 and r.get('conversation_id')==session.cid and r.get('turn_id')==tid
                 and a['opaque_turn']==digest([session.key,tid])
                 and a['fingerprint']==digest([tid,a['question'],a['topic'],a['kind'],a['task']]),
                 'unverified active request')
        saved = db.execute('SELECT row FROM journal WHERE cid=? AND tid=?',(session.cid,tid)).fetchone()
        _require(saved,'missing active row')
        src = json.loads(saved[0])
        _require(turn_key(src)==turn_key(r) and src['user_verbatim']==a['question']
                 and src['user_turn_observed_at_jst']==r['user_turn_observed_at_jst']==a['observed']
                 and src['ledger_appended_at_jst']==r['ledger_appended_at_jst'],'wrong active request')
        # Require both the old specific obstruction and a fully verified current view.
        try:
            session.snapshot(s,grants-{'order_finals'},a['topic'],a['before'],db=db)
        except ValueError as exc:
            if str(exc)!='ambiguous history position':raise
        else:
            return None
        view = session.snapshot(s,grants,a['topic'],a['before'],db=db)
        _require(view['history_status']=='VERIFIED' and session.grants()==grants,'unresolved history')

        return a, s, grants, view, src


def resume_ordered(session, *, generator, inspect, reviewer=None, full=False, review_enabled=True):
    _require('coordinate_resume' not in session.grants(),'use coordinated startup')
    intent = eligible(session)
    if intent is None:
        return None
    a,s,grants,view,src = intent
    tid = a['tid']

    def guard(fn):
        if fn is None:return None
        def safe(*args,**kwargs):
            if session.grants()!=grants or not enabled(session,grants):
                raise PermissionError('resume authorization changed')
            return fn(*args,**kwargs)
        return safe
    return session.dispatch(tid,a['question'],expected=s['version'],topic=a['topic'],kind=a['kind'],
                            task=a['task'],generator=guard(generator),inspect=guard(inspect),
                            reviewer=guard(reviewer),full=full,review_enabled=review_enabled,
                            route=guard(lambda frame:frame))

# PEOS reference runtime. The host supplies permissions and durable storage.
