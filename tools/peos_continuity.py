"""Preload the authorized canon and reconcile a separate correction history.

The host supplies a fresh, independently verified head, a permission check,
and two separately managed record stores. None is inferred from a transcript.
"""
from collections import deque
from copy import deepcopy
from hashlib import sha256
from math import ceil, isfinite
from pathlib import Path
from secrets import token_hex
from threading import RLock
import json
import time


class Hold(ValueError):
    """Keep the original request pending."""


def require(value, reason):
    if not value:
        raise Hold(reason)


def fingerprint(obj):
    raw = json.dumps(obj, ensure_ascii=False, allow_nan=False,
                     sort_keys=True, separators=(',', ':')).encode()
    return sha256(raw).hexdigest()


def seal(scope, generation, records):
    """The index also covers withdrawn/pending entries and the original sources."""
    require(type(generation) is int and generation >= 0, 'generation')
    require(isinstance(records, list), 'record list')
    latest = {}
    previous = 0
    for row in records:
        require(row['scope'] == scope and type(row['order']) is int
                and previous < row['order'] and row['topic'] and row['source']
                and row['state'] in {'CONFIRMED', 'WITHDRAWN', 'PENDING', 'OPEN'}
                and row['checked'] is True and 'old' in row and 'value' in row,
                'correction scope or order')
        previous = row['order']
        latest[row['topic']] = row
    index = {k: v['order'] for k, v in latest.items()}
    return dict(scope=scope, generation=generation, count=len(records),
                last=previous, digest=fingerprint([records, index]))


class Prefetch:
    """One observation per completed exchange. Capacity and costs share one unit."""
    def __init__(self, margin=3):
        require(type(margin) is int and margin > 0, 'margin')
        self.margin = margin
        self.completed = set()
        self.costs = deque(maxlen=20)
        self.reads = {}
        self.cache = None

    def complete(self, turn, cost=None):
        if turn in self.completed:
            return False
        if cost is not None:
            require(type(cost) in (int, float) and isfinite(cost) and cost >= 0, 'cost')
            self.costs.append(cost)
        self.completed.add(turn)
        return True

    def observe(self, segment, read, *, forecast=None, budget=None, used=None,
                unit=None, source=None):
        if segment in self.reads:
            return self.reads[segment]
        p95 = (sorted(self.costs)[ceil(.95*len(self.costs))-1] if self.costs else None)
        reasons = []
        if forecast is not None and len(self.completed)+self.margin >= forecast:
            reasons.append('forecast')
        if budget is not None and used is not None and p95 is not None:
            require(unit and source in ('MEASURED', 'ESTIMATED'), 'capacity metadata')
            if budget-used <= p95*self.margin:
                reasons.append('capacity')
        if not reasons:
            return None
        event = dict(turn=len(self.completed), reasons=reasons, source=source,
                     p95=p95, unit=unit, status='HELD')
        self.reads[segment] = event
        self.cache = None
        try:
            self.cache = read()
            event.update(status='VERIFIED', binding=self.cache[0])
        except (OSError, ValueError, KeyError):
            pass
        return event


class Restore:
    """One instance per authorized owner/conversation. Authority is external.

    authorize() supplies the current trusted pins and speaker, not a package
    self-assertion. head() must check the independent authority and registry.
    """
    def __init__(self, root, scope, authorize, head, primary, backup, clock=time.time,
                 margin=3):
        self.root, self.scope = Path(root), scope
        self.authorize, self.head = authorize, head
        self.primary, self.backup, self.clock = primary, backup, clock
        self.prefetch = Prefetch(margin)
        self.audit = []
        self.confirmed = {}
        self.floor = None

    def policy(self):
        p = deepcopy(self.authorize(self.scope))
        require(p and p['scope'] == self.scope and p['allowed'] is True
                and p['revision'] and p['instructions'] and p['speaker'], 'authority')
        expected = {'prompt/PEOS_CURRENT_'+name+'_JP.md' for name in
                    ('SPEC','RUNTIME_GUARD','PAPER','DESIGNDOC','LOG_ANTHOLOGY')}
        require(set(p['sources']) == expected, 'canon set')
        return p

    def read(self):
        p = self.policy()
        content = {}
        for name, pin in p['sources'].items():
            data = (self.root/name).read_bytes()
            require(sha256(data).hexdigest() == pin, 'canon mismatch')
            content[name] = data.decode('utf-8')
        return fingerprint(p), content

    def observe(self, segment, **options):
        return self.prefetch.observe(segment, self.read, **options)

    def current(self, request):
        nonce = token_hex(20)
        ticket = deepcopy(self.head(self.scope, request, nonce))
        require(ticket and ticket['independent'] is True and ticket['verified'] is True
                and ticket['nonce'] == nonce and ticket['request'] == request
                and ticket['scope'] == self.scope and ticket['registry']
                and ticket['issued'] <= self.clock() < ticket['expires'], 'stale witness')
        mark = ticket['mark']
        require(mark['scope'] == self.scope and type(ticket['floor']) is int
                and type(mark['generation']) is int
                and mark['generation'] >= ticket['floor'] >= 0, 'external floor')
        if self.floor:
            require(mark['generation'] > self.floor['generation'] or mark == self.floor,
                    'generation reversed or reused')
        self.floor = deepcopy(mark)
        return mark, ticket['registry'], ticket['expires']

    def recover(self, mark):
        def checked(store):
            records, index = deepcopy(store.read(self.scope, mark['generation']))
            require(seal(self.scope, mark['generation'], records) == mark, 'digest')
            require(index == {x['topic']:x['order'] for x in records}, 'index')
            return records, index
        try:
            records, index = checked(self.primary)
            origin = 'primary'
        except (OSError, KeyError, ValueError, TypeError):
            records, index = checked(self.backup)
            self.primary.restore(self.scope, deepcopy(mark), records, index)
            records, index = checked(self.primary)
            origin = 'verified backup'
        return {x['topic']: x for x in records if x['order'] == index[x['topic']]}, origin

    def prepare(self, request, topics, actual=None, resume=False):
        """Assemble before generation. Never use a prefetched correction value."""
        p = self.policy()
        cached = self.prefetch.cache
        if cached and cached[0] != fingerprint(p):
            self.prefetch.cache = cached = None
        pin, docs = cached or self.read()
        require(pin == fingerprint(p), 'policy changed')
        mark, registry, deadline = self.current(request)
        values, origin = self.recover(mark)
        rules = {}
        for key, path in p['rules'].items():
            tag = '- RULE_ID: '+chr(96)+key+chr(96)
            require(docs[path].count(tag)==1, 'missing rule')
            fragment = docs[path].split(tag,1)[1].split('\n### ',1)[0]
            require('- REQUIREMENT: ' in fragment, 'missing requirement')
            rules[key] = dict(path=path, text=fragment.split('- REQUIREMENT: ',1)[1].splitlines()[0])
        require(rules, 'empty selection')
        frame = dict(scope=self.scope, request=request, binding=pin, revision=p['revision'],
                     registry=registry, mark=mark, speaker=p['speaker'], rules=rules,
                     instructions=p['instructions'], corrections={k:values[k] for k in topics if k in values})
        missing = [k for k in ('speaker','instructions','corrections','rules')
                   if not actual or actual.get(k) != frame[k]]
        self.check(frame, deadline)
        self.audit.append(dict(request=request, resume=resume, cache=bool(cached),
                               generation=mark['generation'], source=origin, reapplied=missing))
        return frame

    def check(self, frame, deadline=None):
        mark, registry, expiry = self.current(frame['request'])
        require(frame['scope'] == self.scope and frame['binding'] == fingerprint(self.policy())
                and frame['mark'] == mark and frame['registry'] == registry
                and self.clock() < (min(deadline, expiry) if deadline is not None else expiry),
                'changed before commit')

    def confirm(self, frame, verdicts, cost=None):
        """Only the host's inspection of the final answer can consume an opportunity."""
        if not self.prefetch.complete(frame['request'],cost):
            return False
        for key, row in frame['corrections'].items():
            if row['state']=='CONFIRMED' and verdicts.get(key)=='CORRECT':
                token = key, row['order']
                self.confirmed[token] = min(4, self.confirmed.get(token, 0)+1)
        return True


class Pending:
    """Local retry scheduler. A durable host must also deduplicate the request ID."""
    def __init__(self, attempts, delay, cap, clock=time.monotonic):
        require(type(attempts) is int and attempts>0 and 0<delay<=cap, 'retry bounds')
        self.attempts, self.delay, self.cap, self.clock = attempts, delay, cap, clock
        self.lock = RLock()
        self.queue, self.done, self.audit = {}, {}, []

    def submit(self, scope, key, question):
        with self.lock:
            token = scope,key
            if token in self.done:
                require(self.done[token]==question, 'request reused')
                return False
            row = self.queue.setdefault(token,dict(question=question, tries=0, due=self.clock()))
            require(row['question']==question, 'request reused')
            return True

    def poll(self, scope, process, *, reconnect=False):
        with self.lock:
            output = []
            for token in list(self.queue):
                if token[0]!=scope:
                    continue
                row = self.queue[token]
                if not reconnect and (row['tries']>=self.attempts or row['due']>self.clock()):
                    continue
                row['tries'] += 1
                try:
                    result=process(token[1],row['question'])
                    require(result and result.get('delivery') in ('UNCHANGED','REPAIRED'), 'pending')
                except (Hold, OSError) as err:
                    row['due']=self.clock()+min(self.cap,self.delay*2**min(row['tries']-1,32))
                    state=str(err)
                else:
                    output.append(result)
                    self.done[token]=row['question']
                    del self.queue[token]
                    state='COMMITTED'
                self.audit.append((token,row['tries'],reconnect,state))
            return output

