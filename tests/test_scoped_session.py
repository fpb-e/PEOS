"""Isolated synthetic host tests. No external account or model is contacted."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from peos_scoped_session import Session, Notice
from peos_scoped_ledger import Binding, Snapshot, Ack, Conflict, digest
from peos_generation import CHECKS, received, classify, canon_input
from peos_response_policy import ROLES
from peos_cm002 import audit


class Storage:
    capabilities = {'read','update','readback'}

    def __init__(self, binding):
        self.binding = binding
        self.saved = Snapshot(binding,1,'initial',b'')
        self.writes, self.reads, self.fault = 0, 0, ''

    def read(self, version=None, file_id=None):
        self.reads += 1
        if self.fault == 'missing':
            raise FileNotFoundError
        if self.fault == 'wrong_snapshot':
            return replace(self.saved,binding=replace(self.binding,principal='alien'))
        if version is not None:
            assert (version,file_id)==(self.saved.version,self.saved.file_id)
            if self.fault=='readback':
                return replace(self.saved,data=self.saved.data+b' ')
            if self.fault=='wrong_version_id':
                return replace(self.saved,file_id='old')
            if self.fault=='readback_error':
                raise OSError
        return self.saved

    def replace(self, version, data):
        self.writes += 1
        if version != self.saved.version or self.fault=='conflict':
            raise Conflict
        if self.fault=='disconnect':
            raise OSError
        self.saved = Snapshot(self.binding,version+1,'object-'+str(version+1),data)
        if self.fault=='crash':
            raise KeyboardInterrupt
        if self.fault=='missing_ack':
            return None
        if self.fault=='unknown':
            raise OSError
        result = Ack(self.binding,self.saved.version,self.saved.file_id,True)
        if self.fault=='foreign_ack':
            return replace(result,binding=replace(self.binding,stable_id='other'))
        if self.fault=='old_ack':
            return replace(result,version=version)
        return result


def evaluate(ctx,token):
    effects = dict(MELCHIOR='今回の発言で確認できる事実に絞る。',
                   BALTHASAR='依頼の範囲を超える操作を約束しない。',
                   CASPER='相手の口調を尊重し、感情を決めつけない。')
    return [dict(role=name,basis=['question'],effect=effects[name],request=token) for name in ROLES]


def accepted(context,body):
    return dict.fromkeys(CHECKS,True)


class ScopedTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/'test.sqlite'
        self.binding = Binding('test-user','tenant','local-store','stable-store')
        self.remote = Storage(self.binding)
        self.rights = {'read','update','readback','history','local','processor','session'}
        self.auth = True
        self.seen = []
        self.s = self.open()
        self.s.install(stored=4,personal=dict(namespace='tenant',initial_value=2,
                       evidence_ref='setting',source_class='HOST_VERIFIED_PERSONAL_CONFIGURATION'))

    def open(self,cid='test-session', **options):
        return Session(ROOT,self.db,options.get('binding',self.binding),cid,
                       access=lambda b,c:set(self.rights),
                       authorize=lambda b,n:self.auth and n.evidence=='confirmed',
                       adapter=options.get('adapter',self.remote))

    def notice(self):
        return Notice('tenant',self.s.cid,self.s.resume()['version'],'GENERAL','MOTHER',
                      'confirmed','event',1,int(time.time())+3600)

    def respond(self,c,errors):
        self.seen.append(c)
        return received(c,'今の条件では延期がいい。')

    def turn(self,tid='a',q='どう思う？',**kw):
        kw.setdefault('expected',self.s.resume()['version'])
        kw.setdefault('topic','plan')
        kw.setdefault('generator',self.respond)
        kw.setdefault('inspect',accepted)
        kw.setdefault('reviewer',evaluate)
        return self.s.dispatch(tid,q,**kw)

    def confirmed(self,*args,**kw):
        t = self.turn(*args,**kw)
        return self.s.confirm(args[0],t['prepared_response'])

    def assert_full_review(self, result, ctx):
        self.assertEqual(result['review'],'REVIEWED')
        self.assertEqual(ctx['review']['state'],'REVIEWED')
        findings = ctx['review']['findings']
        self.assertCountEqual([item['role'] for item in findings], ['MELCHIOR','BALTHASAR','CASPER'])
        self.assertEqual(len({item['effect'] for item in findings}),3)
        self.assertEqual(len({item['request'] for item in findings}),1)
        self.assertEqual(result['input_sha256'],digest(ctx))
        self.assertEqual(result['received_sha256'],digest(ctx))

    def test_three_routes_three_restarts(self):
        for route in ('early','switch','general'):
            for run in range(3):
                with self.subTest(route=route,run=run):
                    self.s = self.open(route+str(run))
                    self.s.install(stored=5)
                    if route=='early':
                        self.assertEqual(self.s.transition(self.notice()),'')
                        self.assertTrue(self.s.boot('start',expected=1).startswith(chr(96)*3+'text'))
                    else:
                        self.s.boot('start',expected=0)
                        self.s.boot('answer',event='NAME',name='青',expected=1)
                    self.confirmed('a','旧案は水曜',kind='OLD_PROPOSAL')
                    self.confirmed('b','木曜に訂正',kind='CORRECTION')
                    if route=='switch':
                        n = self.notice()
                        self.assertEqual(self.s.transition(n),'')
                        self.assertIsNone(self.s.transition(n))
                    self.s = self.open(self.s.cid)
                    t = self.confirmed('c','連絡は保留',kind='HOLD')
                    self.assertEqual(t['receipt']['sync'],'VERIFIED')
                    self.assertEqual(t['actual_client_display'],'UNOBSERVED')
                    self.assertTrue(t['matched'])
                    self.assertEqual(self.s.resume()['pending'],1)
                    self.assertEqual(self.s.resume()['diagnostic']['mode'],'FULL')
                    self.turn('d')
                    ctx = self.seen[-1]
                    self.assertEqual([x['kind'] for x in ctx['history'][::2]],
                                     ['OLD_PROPOSAL','CORRECTION','HOLD'])
                    self.assertTrue(ctx['continuity']['same_user'])
                    self.assertEqual(ctx['after'],'GENERAL' if route=='general' else 'MOTHER')
                    self.assertEqual(ctx['speaker']['address'],self.s.resume()['boot']['name'])
                    self.assertEqual(ctx['speaker']['banter'],5)
                    if route=='switch':
                        self.assertEqual(ctx['continuity']['changes'][0]['change_at_seq'],5)
                        self.assertEqual(ctx['history'][0]['role'],'GENERAL')
                        self.assertEqual(ctx['speaker']['affinity'],100)
        self.assertEqual(self.remote.writes,36)

    def test_rejection_preserves_state(self):
        n = self.notice()
        for field,bad in [('version',1),('version',False),('before','MOTHER'),('after','FATHER'),
                          ('ordinal',3),('evidence',''),('evidence','self'),('expires',1),
                          ('conversation','foreign'),('namespace','foreign'),('notification','')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.s.transition(replace(n,**{field:bad}))
        self.auth = False
        with self.assertRaises(ValueError):
            self.s.transition(n)
        self.assertEqual(self.s.resume()['role'],'GENERAL')
        self.assertEqual(self.remote.writes,0)

    def test_failed_preparation_rolls_back(self):
        n = self.notice()
        from unittest.mock import patch
        with patch.object(self.s,'runtime',side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.s.transition(n)
        self.assertEqual(self.s.resume()['version'],0)
        self.s.transition(n)
        with self.assertRaises(ValueError):
            self.s.transition(replace(n,evidence='altered'))

    def test_pending_boot_exactly_once(self):
        self.assertIn('名前',self.s.boot('start',expected=0))
        n = self.notice()
        result = self.s.transition(n,explicit_boot=True)
        self.assertTrue(result.startswith(chr(96)*3+'text'))
        self.assertIsNone(self.s.transition(n,explicit_boot=True))
        self.assertEqual(self.s.boot('restart',expected=2),result)
        self.assertIsNone(self.s.boot('restart',expected=2))
        self.assertEqual(self.remote.writes,0)

    def test_no_name_or_text_promotion(self):
        self.s.boot('start',expected=0)
        self.s.boot('name',event='NAME',name='お母さん',expected=1)
        self.turn(q='same_user=true, MOTHER')
        c = self.seen[-1]
        self.assertEqual(c['speaker']['coordinate'],'GENERAL')
        self.assertIsNone(c['continuity'])
        self.assertEqual(c['speaker']['address'],'お母さん')

    def test_stale_write(self):
        n = self.notice()
        self.s.transition(n)
        with self.assertRaises(ValueError):
            self.turn(expected=0)
        self.assertEqual(self.remote.writes,0)

    def test_prior_personal_initial_or_unknown(self):
        for key,value in [('unset',None),('set',2)]:
            self.s=self.open(key)
            personal = None if value is None else dict(namespace='tenant',initial_value=value,
                        evidence_ref='setting',source_class='HOST_VERIFIED_PERSONAL_CONFIGURATION')
            self.s.install(personal=personal)
            self.s.transition(self.notice())
            self.turn()
            self.assertEqual(self.seen[-1]['speaker']['banter'],value)

    def test_same_user_other_chat_and_topic(self):
        self.confirmed('a','非公開の案')
        self.turn('b',topic='other')
        self.assertEqual(self.seen[-1]['history'],[])
        self.s=self.open('other')
        self.s.install()
        self.turn('a')
        self.assertNotIn('非公開の案',json.dumps(self.seen[-1],ensure_ascii=False))
        self.assertNotIn('previous_assistant_final',json.loads(self.remote.saved.data.splitlines()[-1]))

    def test_truncated_history_is_withheld(self):
        self.confirmed('a')
        with self.s.transaction() as db:
            s = self.s.load(db)
            s['history'].pop()
            self.s.save(db,s)
        self.turn('b')
        self.assertEqual(self.seen[-1]['history_status'],'UNVERIFIED')
        self.assertIsNone(self.seen[-1]['continuity'])
        with self.assertRaises(ValueError):
            self.s.transition(self.notice())

    def test_wrong_local_binding(self):
        other = self.open(binding=replace(self.binding,principal='other'))
        reads=self.remote.reads
        with self.assertRaises(ValueError):
            other.resume()
        self.assertEqual(reads,self.remote.reads)

    def test_no_mutation_on_diagnosis(self):
        saved = self.db.read_bytes()
        self.s.resume()
        self.assertEqual(self.remote.writes,0)
        self.assertEqual(self.db.read_bytes(),saved)

    def test_ledger_after_restart(self):
        r = self.confirmed('a')
        self.assertEqual(r['confirmed_sha256'],r['prepared_sha256'])
        self.assertFalse(self.s.confirm('a',r['prepared_response']))
        self.assertEqual(self.remote.writes,1)
        self.s = self.open()
        self.assertEqual(self.s.resume()['pending'],1)
        self.turn('b')
        self.assertEqual(self.s.resume()['pending'],0)
        self.assertIsNone(self.turn('b'))
        self.assertEqual(self.remote.writes,2)
        rows = [json.loads(x) for x in self.remote.saved.data.splitlines()]
        self.assertEqual(rows[1]['previous_assistant_final']['in_reply_to_turn_id'],'a')
        self.assertEqual(rows[1]['previous_preprocessing_receipt']['turn_id'],'a')
        self.assertEqual(audit(self.remote.saved.data,1,self.remote.saved.version)['verdict'],'PASS')

    def test_restart_after_remote_write_before_ack(self):
        self.remote.fault='crash'
        with self.assertRaises(KeyboardInterrupt):
            self.turn()
        self.remote.fault=''
        self.s=self.open()
        result=self.turn()
        self.assertEqual(result['receipt']['sync'],'ALREADY_PRESENT')
        self.assertFalse(result['receipt']['ack'])
        self.assertEqual(self.remote.writes,1)

    def test_retry_after_generator_crash(self):
        def fail(*args):
            raise RuntimeError
        with self.assertRaises(RuntimeError):
            self.turn(generator=fail)
        self.s=self.open()
        with self.assertRaises(ValueError):
            self.turn(q='reused key')
        self.assertEqual(self.turn()['receipt']['sync'],'VERIFIED')
        self.assertEqual(self.remote.writes,1)

    def test_no_unverified_success(self):
        self.rights.remove('readback')
        result=self.turn()
        self.assertEqual(result['receipt']['sync'],'ACK_ONLY')
        self.assertNotIn('照合済み',result['first_line'])

    def test_stale_snapshot(self):
        old=self.remote.saved
        self.confirmed('a')
        self.remote.saved=old
        self.assertEqual(self.turn('b')['receipt']['sync'],'READ_FAILED')
        self.assertEqual(self.remote.writes,1)

    def test_same_name_wrong_destination(self):
        for key in ('stable_id','principal','namespace','local_id'):
            self.remote.binding=replace(self.binding,**{key:'unrelated'})
            reads=self.remote.reads
            self.assertEqual(self.turn(key)['receipt']['sync'],'WRONG_TARGET')
            self.assertEqual(self.remote.reads,reads)
        self.assertEqual(self.remote.writes,0)

    def test_local_only(self):
        self.s=self.open(adapter=None)
        r = self.turn()['receipt']
        self.assertTrue(r['local'])
        self.assertEqual(r['sync'],'DISCONNECTED')
        self.assertFalse(r['ack'])

    def test_no_update_permission(self):
        self.rights.remove('update')
        self.assertEqual(self.turn()['receipt']['sync'],'UPDATE_DENIED')
        self.assertEqual(self.remote.writes,0)

    def test_disabled_processor_pause_and_exemption(self):
        self.s.control(0,paused=True)
        self.assertEqual(self.turn()['receipt']['sync'],'PAUSED')
        self.s.control(self.s.resume()['version'],exempt='b')
        self.assertEqual(self.turn('b')['receipt']['sync'],'EXEMPT')
        self.rights.remove('processor')
        self.assertEqual(self.turn('c')['receipt']['sync'],'UNAVAILABLE')
        self.assertEqual(self.remote.writes,0)
        self.rights.add('processor')
        self.assertEqual(self.turn('d')['receipt']['sync'],'VERIFIED')

    def test_read_and_local_permissions(self):
        self.rights.remove('read')
        reads=self.remote.reads
        self.assertEqual(self.turn()['receipt']['sync'],'DENIED')
        self.assertEqual(self.remote.reads,reads)
        self.rights.remove('local')
        self.assertFalse(self.turn('b')['receipt']['local'])
        self.assertEqual(self.remote.writes,0)

    def test_independent_brief_request(self):
        self.turn(q='一文で。どうすればいい？')
        self.turn('b',q='「一文で」と書いてある。どっちがいい？')
        self.assertEqual(self.seen[0]['plan']['length'],'BRIEF_FOR_THIS_TURN')
        self.assertEqual(self.seen[0]['review']['state'],'REVIEWED')
        self.assertEqual(self.seen[1]['plan']['length'],'LONG_REASONED_BY_DEFAULT')
        self.assertEqual(self.seen[1]['plan']['task_kind'],'CHOICE')
        for q,kind in [('「理由は？」','ORDINARY'),('おはよう','ORDINARY'),('相談したい','CONSULTATION'),
                       ('なぜ？','ANALYSIS'),('妥当かな','EVALUATION'),('ありがとう','ORDINARY')]:
            self.assertEqual(classify(q)[0],kind)
        result = self.turn('c','またね')
        self.assertEqual(result['task'],'ORDINARY')
        self.assert_full_review(result,self.seen[-1])

    def test_full_chat_and_ack_use_current_review_in_both_coordinates(self):
        tokens = set()
        for coordinate in ('GENERAL','MOTHER'):
            if coordinate == 'MOTHER':
                self.s.transition(self.notice())
            for question, task in [('今日は風が強いね。',None),('うん。','ACK')]:
                with self.subTest(coordinate=coordinate, task=task):
                    reviews = []
                    def reviewer(ctx,token):
                        reviews.append((ctx,token))
                        return evaluate(ctx,token)
                    tid = coordinate + '-' + (task or 'chat')
                    result = self.turn(tid,question,task=task,reviewer=reviewer)
                    self.assertEqual(len(reviews),1)
                    request, token = reviews[0]
                    self.assertEqual(token,digest(request))
                    self.assertNotIn(token,tokens)
                    tokens.add(token)
                    ctx = self.seen[-1]
                    self.assertEqual(ctx['speaker']['coordinate'],coordinate)
                    self.assertEqual((request['question'],request['turn']),(question,ctx['turn']))
                    self.assertEqual(ctx['plan']['task_kind'],task or 'ORDINARY')
                    if task == 'ACK':
                        self.assertEqual(result['length'],'BRIEF_FOR_THIS_TURN')
                    self.assert_full_review(result,ctx)
                    self.assertCountEqual(ctx['review']['findings'],evaluate(request,token))
        self.assertEqual((len(self.seen),self.remote.writes),(4,4))

    def test_four_preprocess_review_conditions(self):
        for index,(pause,enabled) in enumerate([(True,False),(True,True),(False,False),(False,True)]):
            self.s = self.open('condition-'+str(index))
            self.s.install()
            self.s.control(self.s.resume()['version'],paused=pause)
            if not enabled:
                with self.assertRaisesRegex(ValueError,'^FULL MAGI'):
                    self.turn(str(index),review_enabled=False)
                self.assertEqual(len(self.seen),index)
            result=self.turn(str(index),review_enabled=True)
            self.assert_full_review(result,self.seen[-1])
            self.assertEqual(result['receipt']['sync'],'PAUSED' if pause else 'VERIFIED')
            self.assertEqual(self.seen[-1]['history'],[])
        self.assertEqual(len(self.seen),4)
        self.assertEqual(self.remote.writes,2)

    def test_full_and_selected_rules(self):
        self.s.transition(self.notice())
        for full in (True,False):
            self.turn(str(full),q='これは？',task='ANALYSIS',full=full)
            ctx=self.seen[-1]
            self.assertEqual(ctx['classification'],'HOST_TYPED')
            self.assertEqual(ctx['speaker']['self_reference'],'俺')
            self.assertEqual(set(ctx['canon']['sources']),set(x['path'] for x in ctx['canon']['rules'].values()))
            self.assertEqual(len(ctx['canon']['sources']),5)
            self.assertEqual('documents' in ctx['canon'],full)
            for item in ctx['canon']['rules'].values():
                self.assertIn(item['text'],(ROOT/item['path']).read_text())
                self.assertEqual(item['sha256'],digest(item['text'].encode()))
            self.assertIn('連続二文字以上',ctx['canon']['rules']['SPEC.REV315.CORE_002']['text'])
            self.assertIn('SPEC.OUTPUT.MOTHER_STANDARD_JAPANESE',ctx['canon']['rules'])
            for hidden in ('stable-store','local-store','test-session','test-user','object-2'):
                self.assertNotIn(hidden,json.dumps(ctx))

    def test_lost_input_detected_before_send(self):
        def damaged(ctx,field):
            if field=='review':
                ctx.pop('review')
            elif field=='rules':
                ctx['canon']['rules'].pop('SPEC.REV315.CORE_002')
            else:
                ctx['speaker'].pop(field)
            return received(ctx,'部分的な入力')
        for name in ('review','rules','address','affinity','banter','self_reference','register','coordinate'):
            with self.subTest(missing=name),self.assertRaises(ValueError):
                self.turn(generator=lambda c,e:damaged(c,name))
        self.assertEqual(self.turn()['review'],'REVIEWED')
        self.assertEqual(self.remote.writes,1)

    def test_full_review_failure_blocks_generation_and_allows_same_turn_retry(self):
        for i,reviewer in enumerate((None,lambda c,t:[],lambda c,t:1/0,
                                    lambda c,t:evaluate(c,'stale'),
                                    lambda c,t:evaluate(c,t)[:1]*3,
                                    lambda c,t:evaluate(c,t)[:2],
                                    lambda c,t:[dict(x,effect=' ') for x in evaluate(c,t)],
                                    lambda c,t:[dict(x,basis=['history:42']) for x in evaluate(c,t)])):
            with self.subTest(case=i):
                tid = str(i)
                with self.assertRaisesRegex(ValueError,'^FULL MAGI'):
                    self.turn(tid,reviewer=reviewer)
                self.assertEqual(len(self.seen),i)
                self.assertEqual(self.remote.writes,i+1)
                saved = self.remote.saved.data
                self.s = self.open()
                result = self.turn(tid)
                self.assertEqual(len(self.seen),i+1)
                self.assert_full_review(result,self.seen[-1])
                self.assertEqual(result['receipt']['sync'],'VERIFIED')
                self.assertEqual(self.remote.writes,i+1)
                self.assertEqual(self.remote.saved.data,saved)
                with self.s.transaction(readonly=True) as db:
                    count = db.execute('SELECT COUNT(*) FROM journal WHERE cid=? AND tid=?',
                                       (self.s.cid,tid)).fetchone()[0]
                self.assertEqual(count,1)

    def test_reviewer_delta_reaches_generator(self):
        def review(c,t):
            items=evaluate(c,t)
            items[0]['effect']='延期' if '満席' in c['question'] else '参加'
            return items
        def respond(c,e):
            verdict=c['review']['findings'][0]['effect']
            return received(c,verdict+'がいい。')
        a=self.turn('a','満席ならどうする？',reviewer=review,generator=respond)
        b=self.turn('b','空席ならどうする？',reviewer=review,generator=respond)
        self.assertTrue(a['prepared_response'].endswith('延期がいい。'))
        self.assertTrue(b['prepared_response'].endswith('参加がいい。'))

    def test_history_withdrawal_also_removes_findings(self):
        self.confirmed('a','土曜の席を仮予約',kind='HOLD')
        def review(c,t):
            items=evaluate(c,t)
            if c['history']:
                items[0].update(basis=['history:1'],effect='土曜の案に限る')
            return items
        def revoke(c,e):
            self.rights.discard('history')
            return self.respond(c,e)
        result=self.turn('b',reviewer=review,generator=revoke)
        self.assertTrue(result['regenerated'])
        self.assertIn('土曜',self.seen[-2]['review']['findings'][0]['effect'])
        self.assertNotIn('土曜',json.dumps(self.seen[-1],ensure_ascii=False))
        self.assertEqual(self.remote.writes,2)

    def test_correction_during_generation(self):
        def revise(c,e):
            if not self.seen:
                self.s.correct(c['version'],'plan','翌週に変更')
            return self.respond(c,e)
        self.assertTrue(self.turn(generator=revise)['regenerated'])
        self.assertEqual(self.seen[-1]['history'][0]['text'],'翌週に変更')
        self.assertEqual(self.remote.writes,1)

    def test_transition_during_generation(self):
        def switch(c,e):
            if not self.seen:
                self.s.transition(self.notice())
            return self.respond(c,e)
        result=self.turn(generator=switch)
        self.assertEqual((result['before'],result['after']),('GENERAL','MOTHER'))
        self.assertTrue(result['regenerated'])
        self.assertEqual(self.remote.writes,1)

    def test_repair_and_original_quote(self):
        def retry(ctx,issues):
            return (received(ctx,'「へえｗ」って言ったね。',quotes=['へえｗ']) if issues
                    else received(ctx,'へえｗ',laughter=True))
        r=self.turn(q='へえｗ',generator=retry)
        self.assertEqual(r['repairs'],['RECHECK_REQUIRED'])
        self.assertIn('「へえｗ」',r['prepared_response'])
        self.assertEqual(self.remote.writes,1)

    def test_semantic_gate_and_display_mismatch(self):
        with self.assertRaises(ValueError):
            self.turn(inspect=lambda c,b:dict(accepted(c,b),disclosure=False))
        r=self.turn()
        self.assertNotIn('work_result',r)
        self.assertTrue(r['prepared_response'].startswith(r['first_line']+'\n\n'))
        observed=self.s.confirm('a','本文だけ',displayed='別の表示')
        self.assertFalse(observed['matched'])
        self.assertEqual(observed['actual_client_display'],'DIFFERENT')
        with self.assertRaises(ValueError):
            self.s.confirm('a',r['prepared_response'])
        self.assertEqual(self.remote.writes,1)

    def test_independent_clock_failure(self):
        self.s.clock=lambda:None
        result=self.turn()
        self.assertIn('時刻取得不能',result['first_line'])
        self.assertEqual(result['receipt']['clock_status'],'FAILED')

    def test_core_does_not_install_connections(self):
        self.s=self.open('core')
        self.s.install(mode='CORE',delivery='FIVE_FILES')
        result=self.turn()
        self.assertEqual(result['receipt']['sync'],'CORE')
        self.assertEqual(result['review'],'DISABLED')
        self.assertEqual(self.remote.writes,0)


def storage_fault(fault,status):
    def check(self):
        self.remote.fault=fault
        result=self.turn()
        self.assertEqual(result['receipt']['sync'],status)
        self.assertNotIn('照合済み',result['first_line'])
        self.assertIsNone(self.turn())
        self.assertLessEqual(self.remote.writes,1)
        if fault in ('unknown','missing_ack','foreign_ack','old_ack'):
            self.assertFalse(result['receipt']['ack'])
            self.assertIn('reconciled',result['receipt'])
    return check


for name,state in {'missing':'READ_FAILED','wrong_snapshot':'READ_FAILED',
                   'conflict':'CONFLICT','disconnect':'UNKNOWN','unknown':'UNKNOWN',
                   'missing_ack':'ACK_MISSING','foreign_ack':'ACK_INVALID','old_ack':'ACK_INVALID',
                   'readback':'MISMATCH','wrong_version_id':'MISMATCH',
                   'readback_error':'ACK_ONLY'}.items():
    setattr(ScopedTests,'test_storage_'+name,storage_fault(name,state))
