"""All observers, dates and correction records here are synthetic."""
from copy import deepcopy
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
from peos_continuity import Restore, Pending, Prefetch, Hold, seal
import test_scoped_session as host
from peos_generation import received


class Store:
    def __init__(self, rows):
        self.data = deepcopy(rows)
        self.index = {r['topic']: r['order'] for r in rows}

    def read(self, scope, generation):
        return self.data,self.index

    def restore(self, scope, mark, rows, index):
        self.data,self.index = deepcopy((rows,index))


class Environment:
    def __init__(self, scope='lab'):
        self.scope=scope
        self.records=[]
        self.now=10
        self.authorized=True
        self.online=True
        self.generation=0
        self.change('plan','東棟')
        manifest=json.loads((ROOT/'admin/REV0.334_OWNER_ACCEPTANCE.json').read_bytes())
        self.policy=dict(scope=scope,allowed=True,revision=manifest['revision'],
                         sources=manifest['five_canon_sha256'],speaker=dict(coordinate='MOTHER',
                         self_reference='俺',address='お母さん'),
                         instructions='親しい標準語。引用の話者は保持。',
                         rules={'SPEC.OUTPUT.MOTHER_STANDARD_JAPANESE':'prompt/PEOS_CURRENT_SPEC_JP.md'})
        self.override={}
        self.restore=Restore(ROOT,scope,self.auth,self.head,self.primary,self.backup,lambda:self.now)

    def change(self,key,value,status='CONFIRMED'):
        self.generation+=1
        prior=next((r['value'] for r in self.records[::-1] if r['topic']==key),None)
        self.records.append(dict(scope=self.scope,order=self.generation,source='event'+str(self.generation),
                                 checked=True,topic=key,value=value,old=prior,state=status))
        self.mark=seal(self.scope,self.generation,self.records)
        self.primary=Store(self.records)
        self.backup=Store(self.records)
        if hasattr(self,'restore'):
            self.restore.primary,self.restore.backup=self.primary,self.backup

    def auth(self,scope):
        return dict(self.policy,allowed=self.authorized)

    def head(self,scope,request,nonce):
        if not self.online:
            raise OSError('offline')
        return dict(dict(scope=scope,request=request,nonce=nonce,mark=self.mark,
                         registry='pinned',independent=True,verified=True,issued=1,
                         expires=20,floor=self.generation),**self.override)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.e=Environment()
        self.r=self.e.restore

    def test_earliest_trigger_once_and_late_forecast(self):
        for i in range(17):
            self.r.prefetch.complete(i,8)
        self.assertIsNone(self.r.observe('s',forecast=21))
        event=self.r.observe('s',budget=200,used=176,unit='char',source='ESTIMATED')
        self.assertEqual(event['reasons'],['capacity'])
        self.assertIs(self.r.observe('s',forecast=19),event)
        self.assertEqual(self.r.observe('t',forecast=18)['turn'],17)

    def test_cost_window_and_retry(self):
        a=Prefetch()
        for i,cost in enumerate([10000]+list(range(1,21))):
            a.complete(i,cost)
        self.assertFalse(a.complete(11,999))
        self.assertIsNone(a.observe('A',self.r.read,budget=90,used=32,unit='unit',source='MEASURED'))
        self.assertEqual(a.observe('A',self.r.read,budget=90,used=33,unit='unit',source='MEASURED')['p95'],19)

    def test_reapply_missing_parts_independently(self):
        frame=self.r.prepare('a',['plan'])
        for key in ('instructions','rules','speaker','corrections'):
            draft=deepcopy(frame)
            del draft[key]
            self.assertEqual(self.r.prepare('a',['plan'],draft,True),frame)
            self.assertEqual(self.r.audit[-1]['reapplied'],[key])

    def test_latest_after_cache(self):
        self.r.observe('s',forecast=3)
        for state in ('CONFIRMED','WITHDRAWN','PENDING','OPEN'):
            self.e.change('plan','北棟',state)
            item=self.r.prepare('q',['plan'],resume=True)['corrections']['plan']
            self.assertEqual((item['state'],item['value']),(state,'北棟'))

    def test_empty_live_is_not_empty_history(self):
        self.e.primary.data=[]
        self.e.primary.index={}
        self.assertEqual(self.r.prepare('a',['plan'])['corrections']['plan']['value'],'東棟')
        self.assertEqual(self.r.audit[-1]['source'],'verified backup')

    def test_corruption_both_copies_is_held(self):
        self.e.primary.index={}
        self.e.backup.data[0]['scope']='other'
        with self.assertRaises(Hold):
            self.r.prepare('a',['plan'])

    def test_stale_witness_after_full_rollback(self):
        old=self.e.mark
        self.e.change('plan','西棟')
        self.r.prepare('a',['plan'])
        self.e.override=dict(mark=old,floor=1)
        with self.assertRaises(Hold):
            self.r.prepare('b',['plan'])

    def test_read_failure_and_permission_change(self):
        self.e.authorized=False
        self.assertEqual(self.r.observe('A',forecast=3)['status'],'HELD')
        self.e.authorized=True
        a=self.r.prepare('a',['plan'])
        self.e.authorized=False
        with self.assertRaises(Hold):
            self.r.check(a)

    def test_untrusted_authority_and_expiry(self):
        self.r.observe('A',forecast=3)
        for failure in (dict(independent=False),dict(verified=False),dict(scope='alien'),
                        dict(request='wrong'),dict(nonce='replay'),dict(expires=10),dict(floor=3)):
            self.e.override=failure
            with self.assertRaises(Hold):
                self.r.prepare('a',['plan'])

    def test_canon_change_is_not_a_cache_hit(self):
        self.r.observe('s',forecast=2)
        self.e.policy['sources'][next(iter(self.e.policy['sources']))]='x'*64
        with self.assertRaises(Hold):
            self.r.prepare('b',['plan'])

    def test_history_is_retained_after_four_applicable_confirmations(self):
        for i,score in enumerate(['WRONG','PARTIAL','UNKNOWN','N/A']+['CORRECT']*6):
            frame=self.r.prepare(i,['plan'])
            self.assertTrue(self.r.confirm(frame,{'plan':score}))
            self.assertFalse(self.r.confirm(frame,{'plan':'CORRECT'}))
        self.assertEqual(self.r.confirmed,{('plan',1):4})
        self.assertEqual(self.r.prepare(12,['plan'])['corrections']['plan']['value'],'東棟')

    def test_limited_retry_then_reconnection(self):
        q=Pending(2,1,4,lambda:self.e.now)
        q.submit('lab','r','場所は？')
        self.e.online=False
        def run(k,question):
            self.r.prepare(k,['plan'])
            return dict(delivery='UNCHANGED')
        for _ in range(4):
            self.assertFalse(q.poll('lab',run))
            self.e.now+=2
        self.assertEqual(len(q.audit),2)
        self.e.online=True
        self.assertEqual(len(q.poll('lab',run,reconnect=True)),1)
        self.assertFalse(q.poll('lab',run,reconnect=True))
        self.assertFalse(q.submit('lab','r','場所は？'))
        with self.assertRaises(Hold):
            q.submit('lab','r','別要求')


class HostPath(unittest.TestCase):
    def setUp(self):
        self.fx=host.ScopedTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.s.boot('start',expected=0)
        self.fx.s.transition(self.fx.notice())
        self.e=Environment(self.fx.s.key)
        self.fx.s.continuity=self.e.restore
        self.topic=dict(actor='制作班',case='配信',target='字幕',task='点検',period='今期',run='一次')
        self.facts=dict(progress=dict(scope=self.topic,draft=True,events=[]))
        self.fx.s.evidence=lambda *args:deepcopy(self.facts)

    def test_context_to_committed_answer(self):
        def generator(context,errors):
            self.assertEqual(context['restored']['corrections']['plan']['value'],'東棟')
            return received(context,'字幕を点検しています。')
        result=self.fx.turn(generator=generator)
        self.assertIn('未確認',result['prepared_response'])
        self.assertTrue(self.fx.s.confirm('a',result['prepared_response'])['matched'])

    def test_revocation_at_route(self):
        def route(frame):
            self.e.authorized=False
            return frame
        with self.assertRaises(Hold):
            self.fx.turn(route=route)
        self.e.authorized=True
        self.assertIsNotNone(self.fx.turn())
        self.assertEqual(self.fx.remote.writes,1)

    def test_changed_fact_at_route(self):
        def route(frame):
            self.facts['progress']['floor']=2
            return frame
        with self.assertRaises(ValueError):
            self.fx.turn(route=route)



class AtomicDispatch(unittest.TestCase):
    def test_interruption_points_have_one_effect(self):
        import sqlite3
        for phase in ('before','cancel','after'):
            with self.subTest(phase=phase):
                db=sqlite3.connect(':memory:')
                self.addCleanup(db.close)
                db.executescript("""
                    CREATE TABLE inventory(stock INTEGER);
                    INSERT INTO inventory VALUES (8);
                    CREATE TABLE allocation(request TEXT PRIMARY KEY,owner TEXT);
                    CREATE TABLE notices(request TEXT PRIMARY KEY);
                """)

                def allocate(owner, interruption=None):
                    if interruption=='before':
                        return None
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        prior=db.execute('SELECT owner FROM allocation WHERE request=?',('slot',)).fetchone()
                        if prior:
                            return 'same' if prior[0]==owner else 'rejected'
                        db.execute('INSERT INTO allocation VALUES (?,?)',('slot',owner))
                        db.execute('UPDATE inventory SET stock=stock-1')
                        if interruption=='cancel':
                            db.rollback()
                            return None
                        db.execute("INSERT INTO notices VALUES ('slot')")
                    return None if interruption=='after' else 'saved'

                self.assertIsNone(allocate('unit-a',phase))
                self.assertEqual(db.execute('SELECT stock FROM inventory').fetchone()[0],
                                 7 if phase=='after' else 8)
                self.assertEqual(allocate('unit-a'),'same' if phase=='after' else 'saved')
                self.assertEqual(allocate('unit-a'),'same')
                self.assertEqual(allocate('unit-b'),'rejected')
                self.assertEqual(db.execute('SELECT stock, (SELECT count(*) FROM allocation), '
                                             '(SELECT count(*) FROM notices) FROM inventory').fetchone(),(7,1,1))

