"""Re-evaluate the affected parts of previously finalized answers from originals.

Host-supplied fact scopes and semantic/impact judgments are explicit inputs.
This component produces review records and a local outbox, never a remote send.
"""
from copy import deepcopy
from dataclasses import dataclass
import re

from peos_continuity import Hold, fingerprint, require
from peos_review_gate import review


@dataclass(frozen=True)
class Passage:
    answer: str
    index: int
    start: int
    end: int
    original: str
    dependencies: tuple


class Recheck:
    """Partition by owner/conversation. Use host-approved topic aliases only."""
    def __init__(self, scope):
        self.scope = scope
        self.originals = {}
        self.passages = {}
        self.dependencies = {}
        self.floor = {}
        self.latest = {}
        self.outbox = {}
        self.previous = {}

    def capture(self, owner, answer, question, text, aliases):
        require(owner == self.scope and answer and answer not in self.originals, 'answer binding')
        require(text and all(isinstance(v,str) and v for v in aliases), 'text and aliases')
        self.originals[answer] = (question,text)
        prior = ()
        for i, m in enumerate(re.finditer(r'[^。！?\n]+[。！?]?|\n',text)):
            clause = m[0]
            topics = {target for word,target in aliases.items() if word in clause}
            if re.match(r'\s*(そのため|このため|したがって|従って|よって|だから)',clause):
                topics.update(prior)
            if not topics and i == 0:
                implied = {target for word,target in aliases.items() if word in question}
                if len(implied) == 1:
                    topics = implied
            item = Passage(answer,i,m.start(),m.end(),clause,tuple(sorted(topics)))
            self.passages[answer,i] = item
            for topic in topics:
                self.dependencies.setdefault(topic,set()).add((answer,i))
            if clause.strip():
                prior = item.dependencies
        return tuple(v for (key,_),v in self.passages.items() if key==answer)

    def update(self, owner, topic, generation, records, assess):
        """Recompute from the original on withdrawal, conflict, loss or recovery.

        assess(passage, affected_records, review_report) returns the semantic
        decision, revised passage and action impact. None means unverified.
        A later independent update is allowed even when another topic is held.
        """
        require(owner==self.scope and type(generation) is int and generation>=1,'source')
        stamp = fingerprint(records)
        last = self.floor.get(topic)
        require(not last or generation>last[0] or (generation,stamp)==last, 'stale or conflicting update')
        self.floor[topic] = (generation,stamp)
        self.latest[topic] = deepcopy(records)
        results = {}
        for key in sorted(self.dependencies.get(topic,())):
            passage = self.passages[key]
            self.outbox.pop(key,None)
            try:
                context = {k: self.latest[k] for k in passage.dependencies}
                checks = {k:review(passage.original,**v) for k,v in context.items()}
                require(all(r['checks'] and r['stable'] and not r['holds'] for r in checks.values()),'held evidence')
                semantic, correction, affects = assess(passage,deepcopy(context),checks)
                require(semantic and correction and type(affects) is bool,'unverified implication')
                for opts in context.values():
                    after = review(correction,**opts)
                    require(after['stable'] and not after['holds'] and after['body']==correction,'inconsistent edit')
                state = fingerprint([semantic,affects])
                previous = self.previous.get(key,{})
                same = state==previous.get('state')
                decision = dict(state=state,body=correction,action=affects,
                                acknowledged=same and previous.get('acknowledged',False))
                self.previous[key] = decision
                results[key] = 'REVIEWED'
                if affects and not decision['acknowledged']:
                    self.outbox[key]=deepcopy(decision)
            except (KeyError,ValueError,TypeError,OSError):
                results[key]='HOLD'
        return results

    def acknowledge(self, key, state):
        require(key in self.outbox and self.outbox[key]['state']==state,'notification changed')
        self.previous[key]['acknowledged']=True
        del self.outbox[key]

