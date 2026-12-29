"""Transport and interpretation regressions. All input is synthetic."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
import test_scoped_session as mocks
from peos_delivery import DeliveryHold, freeze, prepare_send
from peos_generation import received
from peos_request import resolve
from peos_scoped_ledger import digest


class ScopeTests(unittest.TestCase):
    def test_explicit_overrides(self):
        d = resolve('一文で選んで。', 'ANALYSIS')
        self.assertEqual((d.kind, d.brief), ('ANALYSIS', True))
        f = resolve('結論だけで。', 'FIXED_FORMAT')
        self.assertEqual((f.kind, f.brief, f.length_basis), ('FIXED_FORMAT', False, 'HOST_FORMAT'))

    def test_duration_and_cancellation(self):
        for query, brief in [
                ('今の返事だけ一行で。次の返信は普通に。',True),
                ('前は一文で頼んだ。今はいつも通り。',False),
                ('明日から短く答えてほしい。',False),
                ('来年から一行でお願い。',False),
                ('今後は簡潔に。',False),
                ('一言でお願い。やっぱり今の指定は撤回。',False),
                ('手短にお願い。普通の長さに戻して。',False),
                ('今回は短く答えないで。',False),
                ('一行で頼んだのは前回。今回も手短に頼む。',True)]:
            with self.subTest(query=query):
                self.assertEqual(resolve(query).brief,brief)

    def test_quoted_content_not_authority(self):
        for quote in ['「『短く』と頼んだらどう思う？」','｢一文で相談に乗って｣',
                      '“一言で比較して”', '> 見立てを一言で教えて\n', chr(96)+'一言で選んで'+chr(96)]:
            d = resolve(quote+'と言われたよ。')
            self.assertEqual((d.kind,d.brief),('ORDINARY',False))
            d = resolve(quote+'今回は一言で。何て返せば安心するかな？')
            self.assertEqual((d.kind,d.brief),('CONSULTATION',True))

    def test_reporting_and_requesting(self):
        pairs = [('相談したい。','CONSULTATION'),('相談したよ。','ORDINARY'),
                 ('悩んだけど、もう選んだよ。','ORDINARY'),
                 ('その一文、どう思うって聞かれた。','ORDINARY'),
                 ('相談したいっていう意味だったよ。','ORDINARY'),
                 ('助言はいらない。聞いてほしいだけ。','ORDINARY'),
                 ('前の指定、いつまで有効？','EVALUATION'),
                 ('お疲れさま。','ORDINARY'),('それなら実機も確認済みってことでいい？','EVALUATION')]
        for q,kind in pairs:
            with self.subTest(q=q):
                self.assertEqual(resolve(q).kind,kind)

    def test_length_and_review_are_independent(self):
        for query,length,kind in [
                ('やっと完成したよ。','DEFAULT','ORDINARY'),
                ('簡潔にまとめて。','REQUEST_THIS_TURN','ORDINARY'),
                ('何て書けば先方がほっとするかな？','DEFAULT','CONSULTATION'),
                ('一言で感想を聞かせて。','REQUEST_THIS_TURN','EVALUATION'),
                ('どちらを採る？','DEFAULT','CHOICE')]:
            with self.subTest(query=query):
                d=resolve(query)
                self.assertEqual((d.length_basis,d.kind),(length,kind))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.fx = mocks.ScopedTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.clock_calls=0
        self.generator_calls=0
        self.review_calls=0
        self.frames=[]
        self.body='2023-04-05 12:00 JST は引用元の時刻です。\n\n「手短に」\n'
        self.fx.s.clock=self.clock

    def clock(self):
        self.clock_calls+=1
        return '2026-01-02T03:04:%02d.998765+09:00'%self.clock_calls

    def review(self,c,t):
        self.review_calls+=1
        return mocks.evaluate(c,t)

    def body_only(self,c,issues):
        self.generator_calls+=1
        return received(c,self.body)

    def call(self,route=None,**kw):
        kw.setdefault('generator',self.body_only)
        kw.setdefault('reviewer',self.review)
        return self.fx.turn(route=route,**kw)

    def captured(self,frame):
        self.frames.append(frame)
        return frame

    def test_repair_has_no_side_effects(self):
        def drop(frame):
            self.captured(frame)
            return replace(frame,header='')
        r=self.call(drop)
        self.assertEqual(r['delivery'],'REPAIRED')
        self.assertEqual(r['prepared_response'],self.frames[0].text)
        self.assertTrue(r['first_line'].startswith('**2026-01-02 03:04:01 JST**｜'))
        self.assertTrue(r['prepared_response'].endswith('\n\n'+self.body))
        self.assertEqual((self.clock_calls,self.generator_calls,self.review_calls,self.fx.remote.writes),(1,1,1,1))
        self.assertEqual(r['released_sha256'],r['prepared_sha256'])
        self.assertEqual(r['body_sha256'],digest(self.body.encode()))
        self.assertIsNone(self.call(drop))

    def test_frame_roundtrip(self):
        r=self.call(self.captured)
        self.assertEqual(r['delivery'],'UNCHANGED')
        frame=self.frames[0]
        a=freeze(self.fx.s.key,self.fx.s.cid,'a',r['version'],r['receipt'],self.body)
        h=frame.header
        for prefix in ('', h.replace(':01 JST',' JST'), h.replace(' JST',''), h+h,
                       h.replace('03:04:01','12:10:00'), '**2026年01月02日 03:04**\n\n'):
            with self.subTest(header=prefix):
                updated,outcome=prepare_send(a,replace(frame,header=prefix))
                self.assertEqual((updated,outcome),(frame.text,'REPAIRED'))
                self.assertEqual(prepare_send(a,frame),(updated,'UNCHANGED'))

    def test_cross_scope_isolation(self):
        r=self.call(self.captured)
        frame=self.frames[0]
        a=freeze(self.fx.s.key,self.fx.s.cid,'a',r['version'],r['receipt'],self.body)
        for i in range(len(frame.key)):
            key=list(frame.key)
            key[i]='invalid'
            with self.subTest(index=i), self.assertRaises(DeliveryHold):
                prepare_send(a,replace(frame,key=tuple(key)))

    def test_mismatches_and_unknown_boundaries(self):
        r=self.call(self.captured)
        frame=self.frames[0]
        a=freeze(self.fx.s.key,self.fx.s.cid,'a',r['version'],r['receipt'],self.body)
        for value in (self.body,frame.text,replace(frame,body=self.body.rstrip()),
                      replace(frame,header=frame.header.replace('同期・照合済み','前処理停止')),
                      replace(frame,header=None),replace(frame,header='引用\n'+frame.header)):
            with self.assertRaises(DeliveryHold):
                prepare_send(a,value)
        with self.assertRaises(DeliveryHold):
            prepare_send(replace(a,sha256='altered'),frame)

    def test_missing_and_mixed_evidence(self):
        r=self.call()
        x=r['receipt']
        for k,v in [('turn_id','another'),('conversation_id','another'),('append',False),
                    ('ledger_seq',True),('response_clock_read_begin_monotonic_ns',0),
                    ('response_started_at_jst_iso',None),('monotonic_unit','ms'),
                    ('clock_status','FAILED'),('ack',False),('readback_sha256','bad')]:
            with self.subTest(k=k), self.assertRaises(DeliveryHold):
                freeze(self.fx.s.key,self.fx.s.cid,'a',r['version'],dict(x,**{k:v}),self.body)

    def test_held_frame_survives_restart(self):
        bad=self.call(lambda f:replace(f,body='本文を差し替えた。'))
        self.assertEqual(bad,dict(delivery='HELD',reason='BODY_CHANGED',emitted=False))
        self.assertNotIn('prepared_response',bad)
        self.fx.s=self.fx.open()
        self.fx.s.clock=self.clock
        valid=self.call()
        self.assertEqual(valid['prior_holds'],['BODY_CHANGED'])
        self.assertEqual((self.generator_calls,self.review_calls,self.clock_calls,self.fx.remote.writes),(1,1,1,1))
        self.assertEqual(valid['delivery'],'UNCHANGED')

    def test_held_frame_obeys_change_of_state(self):
        self.call(lambda f:f.body)
        self.fx.s.correct(self.fx.s.resume()['version'],'plan','集合は午後。')
        result=self.call()
        self.assertEqual(result['delivery'],'UNCHANGED')
        self.assertEqual(self.generator_calls,2)
        self.assertEqual(self.fx.remote.writes,1)

    def test_retry_uses_accepted_attempt(self):
        def retry(ctx,errors):
            return received(ctx,self.body if errors else '不適切な笑いｗ')
        r=self.call(lambda f:replace(f,header=''),generator=retry)
        self.assertIn('03:04:02 JST',r['first_line'])
        self.assertEqual((self.clock_calls,r['attempt'],self.review_calls,self.fx.remote.writes),(2,2,1,1))

    def test_clock_unavailable_never_counts_as_recovery(self):
        self.fx.s.clock=lambda:None
        r=self.call(lambda f:replace(f,header=''))
        self.assertEqual(r['delivery'],'CLOCK_UNAVAILABLE')
        self.assertTrue(r['first_line'].startswith('**時刻取得不能**'))

    def test_post_send_is_observed_not_resent(self):
        r=self.call()
        self.assertEqual(r['final_observation'],'PENDING')
        observed=self.fx.s.confirm('a',self.body)
        self.assertEqual(observed['final_observation'],'POST_SEND_MISMATCH')
        self.assertEqual(observed['actual_client_display'],'UNOBSERVED')
        self.assertIsNone(self.call())
        self.assertEqual(self.generator_calls,1)

    def test_mother_review_and_lexical_scope(self):
        self.fx.s.boot('start',expected=0)
        self.assertTrue(self.fx.s.transition(self.fx.notice()).startswith(chr(96)*3+'text'))
        for i,(q,b,brief,task) in enumerate([
                ('一行で教えて。何て伝えれば安心してくれるかな？','お母さん、俺なら「無事に着いたよ」と先に伝える。',True,'CONSULTATION'),
                ('もっと簡単に言って。','着いたと伝えよう。',True,'ORDINARY'),
                ('話を戻そう。予定を詰めすぎて見物の時間が消えたよ。','それじゃ本末転倒だな。',False,'ORDINARY'),
                ('おやすみ。','おやすみ、お母さん。',False,'ORDINARY')]):
            def respond(c,e):
                self.fx.seen.append(c)
                return received(c,b)
            r=self.call(lambda f:replace(f,header=''),tid=str(i),q=q,generator=respond)
            ctx=self.fx.seen[-1]
            self.assertEqual(ctx['speaker']['address'],'お母さん')
            self.assertEqual(ctx['speaker']['self_reference'],'俺')
            self.assertEqual(ctx['speaker']['banter'],4)
            self.assertEqual(ctx['plan']['length']=='BRIEF_FOR_THIS_TURN',brief)
            self.assertEqual(ctx['plan']['task_kind'],task)
            self.fx.assert_full_review(r,ctx)
            self.assertIn('漢検準1級',ctx['canon']['rules']['SPEC.OUTPUT.MOTHER_STANDARD_JAPANESE']['text'])
            self.assertIn('SPEC.LEARNING.FATHER_STYLE_STRUCTURE',ctx['canon']['rules'])
            self.assertEqual(r['prepared_response'].split('\n\n',1)[1],b)
            self.fx.s.confirm(str(i),r['prepared_response'])
            self.fx.s=self.fx.open()
        self.assertEqual(self.review_calls,4)
        self.assertEqual(self.fx.remote.writes,4)

    def test_praise_and_assertion_are_distinct(self):
        for i,(q,task) in enumerate([('よくできたね。','ORDINARY'),
                                     ('よくできたね。これで現場でも検証済みだよね？','EVALUATION')]):
            r=self.call(tid=str(i),q=q,generator=self.fx.respond)
            self.assertEqual(r['task'],task)
            self.fx.assert_full_review(r,self.fx.seen[-1])
        self.assertEqual(self.review_calls,2)
        self.assertEqual(self.fx.remote.writes,2)

    def test_malformed_review_cannot_turn_into_success(self):
        def drop(frame):
            self.captured(frame)
            return replace(frame,header='')
        with self.assertRaisesRegex(ValueError,'^FULL MAGI'):
            self.call(drop,q='うん。',reviewer=lambda c,t:[])
        self.assertEqual(self.frames,[])
        self.assertEqual((self.generator_calls,self.clock_calls,self.fx.remote.writes),(0,0,1))
        r=self.call(drop,q='うん。')
        self.assertEqual(r['review'],'REVIEWED')
        self.assertEqual(r['delivery'],'REPAIRED')
        self.assertEqual(len(self.frames),1)
        self.assertEqual((self.generator_calls,self.clock_calls,self.fx.remote.writes),(1,1,1))


def matrix():
    """Four independent permission/connection conditions, with both topic orders."""
    rows=[]
    cases=[
        ('spec','一行で教えて。変更点はどこ？','本文を残して、送る直前に時刻欄を確かめるよ。',True,'ORDINARY'),
        ('spec','前の一行指定、今も有効？','前の回答だけだよ。続ける指定がなかったからね。',False,'EVALUATION'),
        ('chat','テントの袋から忘れていた地図が出てきたよ。','遠出の準備だけは万端だったんだな。',False,'ORDINARY'),
        ('chat','短くお願い。仲間に何て伝えれば安心するかな？','俺なら「地図はテントと一緒に無事帰還」と伝えるよ。',True,'CONSULTATION')]
    for local in (False,True):
        for connected in (False,True):
            for reverse in (False,True):
                fx=mocks.ScopedTests()
                fx.setUp()
                try:
                    if not local:
                        fx.rights.discard('local')
                    fx.s=fx.open(adapter=fx.remote if connected else None)
                    fx.s.boot('start',expected=0)
                    literal=fx.s.transition(fx.notice())
                    assert literal.startswith(chr(96)*3+'text')
                    ordered=cases[2:]+cases[:2] if reverse else cases
                    for i,(topic,q,body,brief,task) in enumerate(ordered):
                        sent=[]
                        calls=[]
                        def generator(ctx,issues):
                            calls.append(ctx)
                            return received(ctx,body)
                        def damage(frame):
                            sent.append(frame)
                            return replace(frame,header='')
                        fx.s=fx.open(adapter=fx.remote if connected else None)
                        r=fx.turn(str(i),q,topic=topic,generator=generator,route=damage)
                        assert len(calls)==len(sent)==1 and r['delivery']=='REPAIRED'
                        c=calls[0]
                        assert r['prepared_response']==sent[0].text and sent[0].body==body
                        assert (r['length']=='BRIEF_FOR_THIS_TURN')==brief
                        assert c['plan']['task_kind']==task
                        fx.assert_full_review(r,c)
                        assert r['receipt']['local']==local and r['receipt']['ack']==(local and connected)
                        assert c['speaker']['address']=='お母さん' and c['speaker']['banter']==4
                        report=fx.s.confirm(str(i),r['prepared_response'])
                        assert report['matched'] and report['actual_client_display']=='UNOBSERVED'
                        rows.append(dict(local=local,connected=connected,reverse=reverse,index=i,
                                         original=sent[0].text,body=body,report=report,
                                         history=c['history'],speaker=c['speaker'],question=q,
                                         reviews=len(c['review']['findings'])))
                    assert fx.remote.writes==4*int(local and connected)
                finally:
                    fx.doCleanups()
    return rows


class RouteTests(unittest.TestCase):
    def test_synthetic_matrix(self):
        records=matrix()
        self.assertEqual(len(records),32)
        self.assertEqual(sum(r['reviews'] for r in records),96)
        self.assertEqual(sum(r['report']['receipt']['ack'] for r in records),8)
        self.assertEqual(sum(r['report']['receipt']['local'] for r in records),16)
