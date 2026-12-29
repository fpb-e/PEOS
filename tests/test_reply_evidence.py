"""All fixtures are synthetic, including simulated assessor records."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from compat_magi import compat_review
from peos_division_core import DivisionRuntime
from peos_reply_evidence import correction_index, project, retention, turn_key, visible_reply
from peos_short_preprocess import DurableTurnJournal, ShortPreprocessor, SyntheticAckStore
from peos_transfer_review import check_trial, plan_digest
from validate_session_log import inspect

TIME = '2030-08-15T17:20:59.003+09:00'
BODY = '訂正前の表記\n\n| a | b |\n|---|---|\n| 1 | 未確認 |\n'


def row(i):
    return dict(conversation_id='C', ledger_seq=i, turn_id=f'T{i}', user_verbatim='同じ質問',
                user_turn_observed_at_jst=TIME)


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.first = row(1)
        self.reply = visible_reply(self.first,BODY,TIME)
        self.second = dict(row(2),previous_assistant_final=self.reply)

    def test_four_states_denominator_and_distinct_missing_clock(self):
        rows=[self.first,self.second,row(3),row(4)]
        rows[0].pop('user_turn_observed_at_jst')
        rows[2]['previous_assistant_final']=visible_reply(self.second,'一部',TIME,status='EXCERPT')
        result=project(rows,'C',pending=turn_key(rows[-1]))
        self.assertEqual(list(result['counts'].values()),[1,1,1,1])
        self.assertEqual(result['full_rate'],1/3)
        self.assertEqual(result['missing_clocks'],1)
        self.assertEqual(result['trailing_full'],0)

    def test_binding_and_source_errors(self):
        for change in [dict(conversation_id='X'),dict(in_reply_to_turn_id='T2'),
                       dict(in_reply_to_ledger_seq=2),dict(assistant_verbatim=BODY.strip()),
                       dict(channel='commentary'),dict(source='SUMMARY'),dict(status='INFERRED'),
                       dict(captured_at_jst=None),dict(in_reply_to_ledger_seq=True)]:
            with self.subTest(change=change):
                r=project([self.first],'C',supplements=[dict(self.reply,**change)])
                self.assertEqual(r['counts']['SOURCE_GAP'],1)
                self.assertEqual(len(r['issues']),1)

    def test_duplicates_and_conflicts_are_not_two_answers(self):
        other=visible_reply(self.first,'異なる原文',TIME)
        result=project([self.first,self.second,self.second],'C',supplements=[self.reply,other,other])
        self.assertEqual(result['total'],2)
        self.assertEqual(len(result['quarantine'][0]['candidates']),2)
        self.assertEqual(result['counts']['FULL'],0)
        self.assertEqual(result['issues'][0]['reason'],'CONFLICT')

    def test_reopen_without_rewriting_a_closed_checkpoint(self):
        rows=[self.first]
        before=project(rows,'C',pending=turn_key(self.first))
        self.assertIsNone(before['full_rate'])
        after=project(rows,'C',supplements=[self.reply,self.reply],pending=turn_key(self.first))
        self.assertEqual((after['trailing_full'],after['closed']),(1,1))
        self.assertEqual(before['counts']['PENDING_ENDPOINT'],1)
        self.assertEqual(after['turns'][0]['responses'][0]['assistant_verbatim'],BODY)
        with self.assertRaises(ValueError):
            project([self.first,self.second],'C',pending=turn_key(self.first))

    def test_image_references_and_omission_do_not_create_extra_turns(self):
        first=dict(self.first,attachments=[{'sha256':'a'},{'sha256':'a'}])
        result=project([first,dict(row(2),record_type='incident')],'C')
        self.assertEqual((result['total'],result['image_references'],result['unique_images']),(1,2,1))

    def test_correction_links_distinguish_feedback_from_correction(self):
        turns=[dict(row(i),user_seq=i*2-1,response_event_seq=i*2) for i in range(1,5)]
        links=[dict(id=str(i),relation=kind,original=turns[0],followup=turns[1],later=turns[2:])
               for i,kind in enumerate(['TEXT_CORRECTION','RATIONALE','STATE_UPDATE','QUIZ_PARTIAL_MATCH'])]
        index=correction_index(turns,links)
        self.assertEqual(sum(x['correction'] for x in index['by_link'].values()),1)
        self.assertEqual(index['by_turn']['T4'],['0','1','2','3'])
        with self.assertRaises(ValueError):
            correction_index(turns,[dict(links[0],followup=dict(turns[1],ledger_seq=9))])

    def test_four_successful_applications_failure_and_no_opportunity(self):
        good=[dict(turn_id=str(i),result='PASS',confirmed_full=True) for i in range(4)]
        self.assertEqual(retention(good)['status'],'PASS')
        self.assertEqual(retention([])['status'],'UNVERIFIED')
        outcome=retention(good[:2]+[good[0],dict(turn_id='x',result='FAIL'),
                          dict(turn_id='y',result='NO_OPPORTUNITY'),dict(turn_id='z',result='PASS')])
        self.assertEqual((outcome['remaining'],outcome['regressions']),(2,['x']))


class EntryTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'test.jsonl'
        self.driver=ShortPreprocessor(DurableTurnJournal(self.path),SyntheticAckStore('A'),'A',0,clock=lambda:TIME)
        self.runtime=DivisionRuntime(ROOT,namespace='A',preprocessor=self.driver,selected_mode='FULL',
                                     authorized_scope=dict(namespace='A',clock=True,record=True,sync=True))

    def send(self,turn,reply=None):
        return self.runtime.dispatch(turn,'質問',[],conversation_id='C',previous_assistant_final=reply, review=compat_review)

    def test_normal_path_retry_and_log_export(self):
        self.send('T1')
        entry=json.loads(self.path.read_bytes())
        reply=visible_reply(entry,BODY,TIME)
        self.assertEqual(self.send('T2',reply)['previous_final_status'],'FULL')
        self.assertTrue(self.send('T2',reply)['duplicate_retry'])
        self.assertEqual(self.send('T3',reply)['previous_final_status'],'DUPLICATE')
        result=self.path.with_suffix('.txt')
        subprocess.run([sys.executable,'-B',str(ROOT/'tools/peos_full_verbatim_logger.py'),
                        str(self.path),str(result),'--conversation','C','--pending-turn','T3'],check=True)
        self.assertEqual(result.read_text().count(BODY),1)
        self.assertTrue(inspect(result)['pass'])
        self.assertEqual(json.loads(Path(str(result)+'.coverage.json').read_bytes())['total'],3)

    def test_bad_previous_does_not_block_current_clock(self):
        self.send('T1')
        bad=visible_reply(dict(row(1),conversation_id='other'),BODY,TIME)
        r=self.send('T2',bad)
        self.assertEqual((r['receipt'],r['previous_final_status']),(TIME,'MISBOUND'))
        self.assertEqual(len(self.path.read_bytes().splitlines()),2)

    def test_clock_failure_is_not_a_fabricated_observation(self):
        self.driver.clock=lambda:None
        self.send('T1')
        original=json.loads(self.path.read_bytes())
        self.assertIsNone(original['observed_at_jst'])
        self.assertEqual(original['clock_status'],'MISSING')

    def test_observed_output_conflict_is_retained_in_journal(self):
        self.send('T1')
        t=json.loads(self.path.read_bytes())
        self.send('T2',visible_reply(t,BODY,TIME))
        result=self.send('T3',visible_reply(t,'別の最終文',TIME))
        self.assertEqual(result['previous_final_status'],'CONFLICT')
        rows=[json.loads(line) for line in self.path.read_bytes().splitlines()]
        self.assertEqual(len(project(rows,'C')['quarantine'][0]['candidates']),2)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.plan=dict(revision='rev0.334',axis='APPLICATION',comparison='REVERSE',mode='COLD',
                       evidence_class='LIVE_SINGLE_TURN',trials=[
                           dict(id=k,input=k,condition=k,allowed=[k],reject='other') for k in ('A','B')])
        self.digest=plan_digest(self.plan)
        self.samples=[dict(id=k,input=k,revision='rev0.334',plan_sha256=self.digest,decision=k,
                           verdict='PASS',model='synthetic',environment='mock',conversation=k,
                           scope='FIVE_CANONS_ONLY',unseen_verified=True,isolated=True,
                           before_explanation=True,rubric_hidden=True,turn_id=k,applicable=True,
                           evidence_class='LIVE_SINGLE_TURN',source='VISIBLE_CONVERSATION_FINAL',
                           status='FULL',response=k,response_sha256=sha256(k.encode()).hexdigest(),
                           reason='synthetic fixture') for k in ('A','B')]

    def test_reversal_requires_a_changed_decision(self):
        self.assertEqual(check_trial(self.plan,self.digest,self.samples),'PASS')
        self.samples[1]['decision']='A'
        self.assertEqual(check_trial(self.plan,self.digest,self.samples),'FAIL')

    def test_unverified_control_or_missing_output_never_passes(self):
        for change in [dict(unseen_verified=False),dict(scope='PRIVATE'),dict(isolated=False),
                       dict(before_explanation=False),dict(applicable=False),dict(status='EXCERPT'),
                       dict(response=''),dict(evidence_class='STATIC_UNIT'),dict(rubric_hidden=False)]:
            with self.subTest(change=change):
                self.assertEqual(check_trial(self.plan,self.digest,[self.samples[0],dict(self.samples[1],**change)]),'UNVERIFIED')
        self.assertEqual(check_trial(self.plan,self.digest,[]),'NOT_RUN')

    def test_held_decision_and_locked_plan(self):
        self.plan['comparison']='HOLD'
        with self.assertRaises(ValueError):
            check_trial(self.plan,self.digest,self.samples)
        self.plan['trials'][1]['allowed']=['A']
        frozen=plan_digest(self.plan)
        records=[dict(x,decision='A',plan_sha256=frozen) for x in self.samples]
        self.assertEqual(check_trial(self.plan,frozen,records),'PASS')
