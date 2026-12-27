"""Private per-principal host storage for verified reply/receipt pairs.
Does not upgrade local evidence to external delivery or client display."""
from contextlib import closing
from dataclasses import asdict
import json,sqlite3
from peos_scoped_ledger import digest,encode

class EndpointStore:
    def __init__(self,file,binding):
        self.file,self.binding=file,binding
        with closing(sqlite3.connect(file)) as c, c:
            c.execute('CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY, owner TEXT NOT NULL)')
            c.execute('INSERT OR IGNORE INTO owner VALUES(1,?)',(encode(asdict(binding)),))
            self.check(c,binding)
            c.execute('CREATE TABLE IF NOT EXISTS archive(key TEXT PRIMARY KEY, body TEXT NOT NULL, sha TEXT NOT NULL)')
    def check(self,c,binding):
        if binding!=self.binding or c.execute('SELECT owner FROM owner WHERE id=1').fetchone()!=(encode(asdict(binding)),):
            raise ValueError('unbound owner')
    def check_pair(self,binding,key,obj):
        try:
            a=obj['pair']['final'];r=obj['pair']['receipt']
            if (r.get('destination')!=asdict(binding) or obj['binding']!=asdict(binding) or key!=digest([asdict(binding),r['conversation_id'],r['ledger_seq'],r['turn_id']])
                or (a['conversation_id'],a['in_reply_to_ledger_seq'],a['in_reply_to_turn_id'])!=(r['conversation_id'],r['ledger_seq'],r['turn_id'])
                or a.get('channel','final')!='final' or a['status']!='FULL' or a['source']!='VISIBLE_CONVERSATION_FINAL' or digest(a['assistant_verbatim'].encode())!=a['sha256_utf8']):
                raise ValueError('mismatched endpoint')
        except (KeyError,TypeError,AttributeError) as ex:
            raise ValueError('malformed endpoint') from ex
    def deposit(self,binding,key,obj):
        with closing(sqlite3.connect(self.file)) as c, c:
            c.execute('BEGIN IMMEDIATE')
            self.check(c,binding)
            self.check_pair(binding,key,obj)
            data=(key,encode(obj),digest(obj))
            c.execute('INSERT OR IGNORE INTO archive VALUES(?,?,?)',data)
            if c.execute('SELECT * FROM archive WHERE key=?',(key,)).fetchone()!=data:
                raise ValueError('conflicting endpoint')
        return data[2]
    def read(self,binding,key):
        with closing(sqlite3.connect(self.file)) as c:
            self.check(c,binding)
            data=c.execute('SELECT body,sha FROM archive WHERE key=?',(key,)).fetchone()
            if not data or digest(json.loads(data[0]))!=data[1]:
                raise ValueError('damaged endpoint')
            obj=json.loads(data[0])
            self.check_pair(binding,key,obj)
            return obj

# Part of the scoped PEOS host interface.
