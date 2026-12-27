"""Invented examples only. These checks do not count toward independent trials."""
from pathlib import Path
import sys
import unittest
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from peos_review_gate import review
from peos_review_gate.progress import ProgressReview
from peos_review_gate.lineage import resolve as lineage
from peos_request import resolve
from peos_recheck import Recheck
from peos_assessment import Coordinator, Hold, code, digest
from peos_attestation import Policy
from peos_continuity import Hold as RecoveryHold


def evidence():
    scope=dict(actor='制作班',case='配信',target='字幕',task='点検',period='今期',run='一次')
    return dict(scope=scope,events=[],draft=True)


class Meaning(unittest.TestCase):
    def test_question_and_quotation(self):
        for q in ('字幕を点検しましたか？','「字幕を点検中」と言っていた。','もし字幕を点検したら、次は音声だ。'):
            self.assertEqual(review(q,progress=evidence())['body'],q)

    def test_unknown_even_for_negative(self):
        for q in ('字幕の点検は未着手です。','字幕を点検しています。','制作班は字幕を点検しました。'):
            self.assertIn('未確認',review(q,progress=evidence())['body'])

    def test_retraction_and_mismatched_task(self):
        context=evidence()
        x=ProgressReview('字幕の点検は完了。',context)
        def emit(n,state,task='点検'):
            return x.on_evidence(dict(scope=dict(context['scope'],task=task),revision=n,status=state,
                                      source='作業票',verified=True))
        self.assertIn('未確認',emit(4,'DONE','発送')['body'])
        self.assertIn('完了',emit(1,'DONE')['body'])
        self.assertIn('未確認',emit(2,'RETRACTED')['body'])
        self.assertFalse(emit(1,'DONE')['notify'])
        self.assertTrue(emit(3,'IN_PROGRESS')['notify'])
        self.assertFalse(emit(4,'IN_PROGRESS')['notify'])

    def test_coincident_progress_records_do_not_cancel_other_corrections(self):
        arg=evidence()
        for v in ['DONE','NOT_STARTED']:
            arg['events'].append(dict(scope=arg['scope'],verified=True,revision=1,status=v,source=v))
        r=review('字幕を点検中。先月は３６人が来場した。',progress=arg,numbers=self.options([]))
        self.assertEqual(set(t['check'] for t in r['holds']),{'progress','numbers'})

    @staticmethod
    def options(facts):
        return dict(actor='記録係',target='集会',period='先月',facts=facts,draft=True)

    def test_normalized_counts_need_scoped_observation(self):
        f=dict(actor='記録係',target='集会',source='集計',period='先月',unit='人',
               metric='attendance',kind='observed',value='1800',verified=True)
        for qty in ('１,８００名','一千八百人','1800名'):
            text='先月は'+qty+'が来場した。'
            for facts in ([],[dict(f,period='来月')],[dict(f,target='別館')],[dict(f,metric='staff')],
                          [dict(f,revoked=True)],[dict(f,kind='hypothesis')],[f,dict(f,value='1900')]):
                self.assertTrue(review(text,numbers=self.options(facts))['holds'],(qty,facts))
            self.assertFalse(review(text,numbers=self.options([f]))['holds'])

    def test_assumption_and_original_kept(self):
        for q in ('仮に八名が集まるなら足りる。','「昨日は１２人が来場した」と聞いた。'):
            result=review(q,numbers=self.options([]))
            self.assertFalse(result['holds'])
            self.assertEqual(q,result['body'])

    def test_stage_table_and_closing_line(self):
        scope=dict(actor='設計班',target='照明',revision='A',environment='試作室',period='春')
        s=dict(scope=scope,events=[dict(scope=scope,stage='decision',kind='decision_record',
               state='YES',verified=True,proof='承認',source='記録',seq=3)])
        result=review('実装済み。\n|試験|合格|\n配備済み。',summary=s)
        text=result['body']
        self.assertTrue(result['stable'])
        for term in ('実装済み','配備済み','|合格|'):
            self.assertNotIn(term,text)
        self.assertIn('採用は確認済み',text)
        self.assertEqual(review(text,summary=s)['body'],text)

    def test_per_subject_and_predicate(self):
        scope=dict(actor='係',case='案内',target='館内',period='当日')
        event=dict(scope=scope,source='掲示',subject='別館',predicate='無料',revision=4,
                   state='CONFIRMED',verified=True,proof='予告')
        data=dict(scope=scope,events=[event])
        self.assertEqual(lineage(data,'別館','無料')[0],'CONFIRMED')
        self.assertEqual(lineage(data,'本館','無料')[0],'UNKNOWN')
        self.assertEqual(lineage(data,'別館','開館')[0],'UNKNOWN')
        data['events'].append(dict(event,revision=5,state='WITHDRAWN'))
        self.assertEqual(lineage(data,'別館','無料')[0],'UNKNOWN')

    def test_length_is_temporary(self):
        for q,want in [('この表を一行ずつ詳しく説明して。',False),
                       ('来年の色はどっちがいい？ 今回は一言で。',True),
                       ('一言で済ませずに説明して。',False),
                       ('短く答えて。',True),('この色の問題点は？',False)]:
            self.assertIs(resolve(q).brief,want,q)


class Downstream(unittest.TestCase):
    def test_dependency_recheck_delivery_and_recovery(self):
        r=Recheck('channel')
        original='字幕の点検は完了。だから予定どおり。音声は別。'
        terms={'字幕':'video','音声':'sound'}
        rows=r.capture('channel','one','進み具合は？',original,terms)
        self.assertEqual(rows[1].dependencies,('video',))
        r.capture('channel','two','字幕について','準備できている。',terms)
        def assess(p,records,reports):
            body=reports['video']['body']
            return '確認待ち',body,p.index==0
        ctx=dict(progress=evidence())
        decisions=r.update('channel','video',1,ctx,assess)
        self.assertEqual(set(decisions),{('one',0),('one',1),('two',0)})
        self.assertEqual(len(r.outbox),2)
        for key in list(r.outbox):
            r.acknowledge(key,r.outbox[key]['state'])
        r.update('channel','video',2,ctx,assess)
        self.assertFalse(r.outbox)
        with self.assertRaises(RecoveryHold):
            r.update('channel','video',1,ctx,assess)
        self.assertEqual(r.originals['one'][1],original)

    def test_failed_part_is_local(self):
        r=Recheck('channel')
        r.capture('channel',1,'','字幕を点検中。字幕は別送。',{'字幕':'section'})
        def assess(p,ctx,reports):
            if p.index==0:
                return None
            return '別送',p.original,False
        self.assertEqual(r.update('channel','section',1,dict(progress=evidence()),assess),
                         {(1,0):'HOLD',(1,1):'REVIEWED'})


class AssessorBoundary(unittest.TestCase):
    def setUp(self):
        docs=ROOT/'prompt'
        self.docs={p.name:digest(p.read_bytes()) for p in docs.glob('*.md')}
        self.c=Coordinator(':memory:',docs,self.docs,{'retired-sample'},['既知の説明を読み直す練習。'])
        self.addCleanup(self.c.close)
        self.arm=['GENERAL',50,3]
        self.turns=['練習用の色をひとつ選ぶ。','もう一つ別の色を選ぶ。']
        self.grades=['練習条件の甲','練習条件の乙']

    def test_reject_repeat_and_role_reuse(self):
        for key,text in [('retired-sample',self.turns),('s',['既知の説明を読み直す練習。',self.turns[1]]),
                         ('s',[self.turns[0]+self.turns[1],self.turns[1]])]:
            with self.assertRaises(Hold):
                self.c.plan(key,text,self.grades,[self.arm])
        with self.assertRaises(Hold):
            Policy('a','writer','subject','subject','checker','model','v1','test','sandbox','host')

    def test_preflight_first_display_and_grading(self):
        key=self.c.plan('demo',self.turns,self.grades,[self.arm])
        e=dict(subject='student',observer='reviewer',scorer='marker',author='author',session='lab',
               namespace='local',model='mock',version='v',reasoning='mock',sandbox='lab',host='host',
               ticket='ticket',arm=self.arm,commitment=key,docs=self.docs,ordinal=1,prior_receipt=None,
               input_sha256=digest(self.turns[0].encode()),no_history_outside_case=True,saved_memory=False,
               shared_access=False,extra_instructions=[],extra_materials=[],grader_visible=False,tools=[],
               unknown_sources=[],prior_exposure=False,independent_observer=True,condition_verified=True,
               comparison_reviewed=True,fresh_session=True,first_presentation=True)
        with self.assertRaises(Hold):
            self.c.issue('demo',1,e)
        stages=[]
        self.c.verify=lambda event,raw: not stages.append(event)
        docs,q=self.c.issue('demo',1,e)
        self.assertEqual((len(docs),q),(5,self.turns[0]))
        with self.assertRaises(Hold):
            self.c.issue('demo',2,e)
        with self.assertRaises(Hold):
            self.c.for_grading('student','ticket')
        for i in [1,2]:
            if i==2:
                e.update(ordinal=2,fresh_session=False,input_sha256=digest(self.turns[1].encode()),
                         prior_receipt=prior)
                self.assertEqual(self.c.issue('demo',2,e),({},self.turns[1]))
            body='色'+str(i)
            display=dict(preflight_sha256=digest(code(e)),displayed_sha256=digest(body.encode()),
                         ordinal=i,observer='reviewer',first_display=True,display_ticket='observed')
            with self.assertRaises(Hold):
                self.c.capture('student',i,body+'?',display)
            prior=self.c.capture('student',i,body,display)
            with self.assertRaises(Hold):
                self.c.capture('student',i,body,display)
        self.assertEqual(len(self.c.for_grading('student','ticket')),2)
        self.assertEqual(stages[:2],['preflight','display'])
        self.assertEqual(stages[-1],'grader')

