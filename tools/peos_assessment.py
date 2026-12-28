"""PEOS assessment coordinator. NEVER give the subject this module or database.
Trusted external services, physical access control and actual display are not simulated here.
The caller is the coordinator. The host, not the subject, supplies verify(event, bound_bytes).
"""
from pathlib import Path
import json, hashlib, sqlite3, unicodedata, re
from contextlib import contextmanager
from datetime import datetime, timezone

CANON_ORDER = tuple('PEOS_CURRENT_' + name + '_JP.md' for name in
                    ('SPEC','RUNTIME_GUARD','DESIGNDOC','PAPER','LOG_ANTHOLOGY'))

class Hold(ValueError):
    """No exposure or grading credit permitted."""
def require(v, reason):
    if not v: raise Hold(reason)
def code(o):
    return json.dumps(o,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
def digest(b): return hashlib.sha256(b).hexdigest()
def now(): return datetime.now(timezone.utc).isoformat()
def valid(x):
    return type(x) is str and x.strip().upper() not in ('','NONE','UNKNOWN','UNVERIFIED','N/A')
def norm(s):
    # Do not equate different numerical values. A separate reviewer must inspect semantics.
    return ''.join(x for x in unicodedata.normalize('NFKC',s).casefold() if x.isalnum())
class Coordinator:
    """Separate held-out text track. No remote calls. Store outside the subject sandbox.
    Only issue() returns the presentable inputs. Controls and answers are assessor-only.
    """
    def __init__(self,db,docs_dir,pins,reserved,known,verify=None):
        """Only the assessment authority supplies the registry and expected document hashes."""
        self.docs = {f.name:f.read_bytes() for f in Path(docs_dir).glob('*.md')}
        require(set(self.docs)==set(CANON_ORDER) and {k:digest(b) for k,b in self.docs.items()}==pins, 'canon mismatch')
        require(reserved and known and all(valid(s) for s in (*reserved,*known)), 'registry unavailable')
        self.docs = {k: self.docs[k] for k in CANON_ORDER}
        self.reserved = frozenset(reserved)
        self.known = {norm(s) for s in known if norm(s)}
        require(self.known, 'empty exposure list')
        self.public=tuple(norm(b.decode()) for b in self.docs.values())
        self.doc_ids={n:digest(b) for n,b in self.docs.items()}
        self.verify=verify
        self.conn=sqlite3.connect(db,isolation_level=None)
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS sealed(k TEXT PRIMARY KEY, material BLOB, commitment TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS used(text_norm TEXT PRIMARY KEY,k TEXT);
        CREATE TABLE IF NOT EXISTS run(subject TEXT PRIMARY KEY, session TEXT UNIQUE, namespace TEXT UNIQUE,
                                  k TEXT, arm BLOB, setup BLOB, UNIQUE(k,arm));
        CREATE TABLE IF NOT EXISTS issued(subject TEXT, n INTEGER, receipt BLOB, at TEXT, PRIMARY KEY(subject,n));
        CREATE TABLE IF NOT EXISTS answers(subject TEXT,n INTEGER,body TEXT,receipt BLOB,at TEXT,PRIMARY KEY(subject,n));
        """)
        self.conn.execute('PRAGMA synchronous=FULL')
    def close(self): self.conn.close()
    @contextmanager
    def _transaction(self):
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.conn.commit()
        except sqlite3.IntegrityError as e:
            self.conn.rollback()
            raise Hold('duplicate, no overwrite') from e
        except BaseException:
            self.conn.rollback()
            raise
    def _check(self,event,receipt):
        try: ok=callable(self.verify) and self.verify(event,code(receipt)) is True
        except Exception: ok=False
        require(ok,'independent verification required: '+event)
    def plan(self,k,turns,grading,arms):
        """Private human-reviewed design. Bind this exact commitment in the external registry."""
        require(valid(k) and k not in self.reserved and k not in ('N6','B2'),'retired or reserved ID')
        require(type(turns) is list and turns and type(grading) is list and len(turns)==len(grading),'one rubric per turn')
        require(all(valid(t) and norm(t) for t in turns+grading),'nonempty text required')
        require(type(arms) is list and arms,'condition required')
        for a in arms:
            require(type(a) is list and len(a)==3,'role/affinity/tone required')
            role,aff,tone=a
            require(role in ('GENERAL','FATHER','MOTHER') and type(aff)is int and
                    1<=aff<=100 and (role=='GENERAL' or aff==100) and type(tone)is int and 2<=tone<=5,'invalid condition')
        require(len({code(a) for a in arms})==len(arms),'duplicated arm')
        group=code(dict(k=k,turns=turns,grading=grading,arms=arms,docs=self.doc_ids))
        item=json.loads(group)
        visible=[norm(t) for t in item['turns']]
        for i,s in enumerate(visible):
            require(not any(s in doc for doc in self.public),'published in canon')
            require(s not in self.known and not any(v in s for v in self.known if len(v)>=10),'previous exposure')
            require(not any(v in s for v in visible[i+1:]),'future prompt exposed')
            require(not any(norm(v) in s for v in item['grading']),'grading text exposed')
            require(not re.search(r'採点基準|正解[：:]|模範解答|expected[：:]|rubric[：:]',item['turns'][i],re.I),'grading field')
        with self._transaction():
            for s in visible:
                self.conn.execute('INSERT INTO used VALUES (?,?)',(s,k))
            self.conn.execute('INSERT INTO sealed VALUES (?,?,?)',(k,group,digest(group)))
        return digest(group)  # unpublished on coordinator only; not authorization
    def _plan(self,k):
        row=self.conn.execute('SELECT material,commitment FROM sealed WHERE k=?',(k,)).fetchone()
        require(row and digest(row[0])==row[1],'unsealed or changed plan')
        p=json.loads(row[0])
        require(p['k']==k and p['docs']==self.doc_ids,'different scope')
        return p,row[1]
    def issue(self,k,n,evidence):
        """Only this return value is a subject payload. Never issue two turns at once."""
        require(type(n)is int and n>=1 and type(evidence)is dict,'missing evidence')
        e=json.loads(code(evidence))
        fields='subject observer scorer author session namespace model version reasoning sandbox host ticket'.split()
        require(all(valid(e.get(a)) for a in fields),'missing binding')
        require(len({e[x].strip().casefold()for x in ('subject','observer','scorer','author')})==4,
                'people must be distinct')
        subject=e['subject']
        with self._transaction():
            p,commit=self._plan(k)
            require(n<=len(p['turns']) and code(e.get('arm')) in [code(a)for a in p['arms']],'invalid turn or condition')
            require({a:digest(b)for a,b in self.docs.items()}==self.doc_ids,'documents changed')
            payload=p['turns'][n-1]
            prev=None
            if n>1:
                r=self.conn.execute('SELECT receipt FROM answers WHERE subject=? AND n=?',(subject,n-1)).fetchone()
                require(r,'prior answer not fixed')
                prev=digest(r[0])
            expected=dict(commitment=commit,docs=self.doc_ids,ordinal=n,prior_receipt=prev,
                          input_sha256=digest(payload.encode()),no_history_outside_case=True,
                          saved_memory=False,shared_access=False,extra_instructions=[],extra_materials=[],
                          grader_visible=False,tools=[],unknown_sources=[],prior_exposure=False,
                          independent_observer=True,condition_verified=True,comparison_reviewed=True,
                          fresh_session=(n==1),first_presentation=True)
            require(all(x in e and code(e[x])==code(v) for x,v in expected.items()),'uncertain isolation')
            setup=code({x:e[x]for x in fields[:-1]+['arm','commitment']})
            if n==1:
                self.conn.execute('INSERT INTO run VALUES (?,?,?,?,?,?)',
                                  (subject,e['session'],e['namespace'],k,code(e['arm']),setup))
            else:
                require(self.conn.execute('SELECT setup FROM run WHERE subject=?',(subject,)).fetchone()==(setup,),
                        'identity or settings changed')
            self._check('preflight',e)
            self.conn.execute('INSERT INTO issued VALUES (?,?,?,?)',(subject,n,code(e),now()))
        return (self.docs.copy() if n==1 else {},payload)
    def capture(self,subject,n,body,observed):
        """Store only when the independent observer confirms this exact first display."""
        require(valid(subject) and type(n)is int and n>0 and valid(body) and type(observed)is dict,'invalid capture')
        with self._transaction():
            row=self.conn.execute('SELECT receipt FROM issued WHERE subject=? AND n=?',(subject,n)).fetchone()
            require(row,'no issued question')
            e=json.loads(row[0])
            receipt=json.loads(code(observed))
            expected=dict(preflight_sha256=digest(row[0]),displayed_sha256=digest(body.encode()),
                          ordinal=n,observer=e['observer'],first_display=True)
            require(all(k in receipt and code(receipt[k])==code(v)for k,v in expected.items()) and
                    valid(receipt.get('display_ticket')),'unbound display')
            self._check('display',receipt)
            self.conn.execute('INSERT INTO answers VALUES (?,?,?,?,?)',(subject,n,body,code(receipt),now()))
        return digest(code(receipt))
    def for_grading(self,subject,attestation):
        """Private evaluator endpoint, unavailable before the final display."""
        r=self.conn.execute('SELECT k,setup FROM run WHERE subject=?',(subject,)).fetchone()
        require(r,'no run')
        p,commit=self._plan(r[0])
        answers=self.conn.execute('SELECT body,receipt FROM answers WHERE subject=? ORDER BY n',(subject,)).fetchall()
        require(len(answers)==len(p['turns']),'unfinished')
        require(all(digest(body.encode())==json.loads(rct)['displayed_sha256'] for body,rct in answers),'answer changed')
        require(valid(attestation),'missing grading authority')
        self._check('grader',dict(subject=subject,commitment=commit,scorer=json.loads(r[1])['scorer'],
                                  receipts=[digest(rct)for _,rct in answers],ticket=attestation))
        return tuple((a,b,c[0]) for a,b,c in zip(p['turns'],p['grading'],answers,strict=True))
