"""Synthetic tests. No production account or private evidence is needed."""
import copy,json,sys,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'tests')]
import cm002_vectors as vectors
from peos_cm002 import audit
from peos_review import quiz_at,weekly_review,PRINCIPLES,COORDINATES,isolated_coverage,source_scope
from peos_clock_receipt import compose,wall
from peos_reply_evidence import visible_reply
from peos_short_preprocess import DurableTurnJournal,ShortPreprocessor,SyntheticAckStore
from compat_magi import compat_review
from peos_division_core import DivisionRuntime,surface_violations

class SavedRecordCases(unittest.TestCase):
    pass

def make_case(code,verdict,sync):
    def test(self):
        data,seq,version=vectors.synthetic()
        raw,ver=vectors.mutate(data,code,version)
        result=audit(raw,seq,ver)
        self.assertEqual((result['verdict'],result['sync']),(verdict,sync),result)
    return test
for code,description,verdict,sync in vectors.CASES:
    setattr(SavedRecordCases,'test_'+code,make_case(code,verdict,sync))

class IntegratedReview(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file=Path(temp.name)/'demo.jsonl'
        self.store=SyntheticAckStore()
        self.driver=ShortPreprocessor(DurableTurnJournal(self.file),self.store,'SYNTHETIC_LEDGER',0)
        self.runtime=DivisionRuntime(ROOT,namespace='D',preprocessor=self.driver,selected_mode='FULL',
                                     authorized_scope=dict(namespace='D',clock=True,record=True,sync=True))
    def send(self,n,**kw):
        return self.runtime.dispatch('turn'+str(n),'出題',[],lambda:'本文',conversation_id='session',**kw, review=compat_review)
    def test_replay_before_and_after(self):
        first=self.send(1)
        raw=self.file.read_bytes()
        self.assertEqual(audit(raw,1,1)['verdict'],'HOLD')
        reply=visible_reply(json.loads(raw),first['prepared_response'],wall())
        self.send(2,previous_assistant_final=reply,previous_preprocessing_receipt=first['preprocessing_receipt'])
        result=audit(self.file.read_bytes(),1,2)
        self.assertEqual((result['sync'],result['order'],result['header']),('ACK_ONLY','PASS','PASS'),result)
        self.assertTrue(self.file.read_bytes().startswith(raw))
        self.assertEqual(len(self.store.sync_calls),2)
        self.assertEqual(audit(self.file.read_bytes(),2,2)['verdict'],'HOLD')
    def test_visible_failure_after_successful_preparation(self):
        first=self.send(1)
        raw=self.file.read_bytes()
        reply=visible_reply(json.loads(raw),'本文だけ',wall())
        self.send(2,previous_assistant_final=reply,previous_preprocessing_receipt=first['preprocessing_receipt'])
        verdict=audit(self.file.read_bytes(),1,2)
        self.assertEqual((verdict['order'],verdict['header'],verdict['verdict']),('PASS','FAIL','FAIL'))
    def test_inconsistent_render(self):
        result=self.send(1)
        with self.assertRaises(ValueError):compose(dict(result,prefix=''), '本文')
    def test_foreign_receipt_does_not_prevent_observation(self):
        first=self.send(1)
        reply=visible_reply(json.loads(self.file.read_bytes()),first['prepared_response'],wall())
        self.send(2,previous_assistant_final=reply,previous_preprocessing_receipt=dict(first['preprocessing_receipt'],conversation_id='another'))
        rows=list(map(json.loads,self.file.read_bytes().splitlines()))
        self.assertEqual(rows[-1]['previous_receipt_status'],'MISBOUND')
        self.assertTrue(rows[-1]['observed_at_jst'])
    def test_conflict_sync(self):
        self.store.version=1
        r=self.send(1)
        self.assertEqual(r['preprocessing_receipt']['sync_state'],'CONFLICT')
        self.assertNotIn('同期済',r['prefix'])
    def test_invalid_json(self):
        self.assertEqual(audit(b'!',1,2)['verdict'],'HOLD')
    def test_exempt_only_with_reference(self):
        raw,n,ver=vectors.synthetic()
        orig=json.loads(raw.splitlines()[0])
        orig['review_exemption']='FIXED_BOOT'
        self.assertEqual(audit(vectors.line(orig),n,ver)['verdict'],'HOLD')
        orig['verified_exception_ref']='test-ref'
        self.assertEqual(audit(vectors.line(orig),n,ver)['verdict'],'EXEMPT')
    def test_mark(self):
        self.assertFalse(surface_violations('まぁ、定休日に出勤か♨️',tone='LIGHT_JOKE'))
        for phrase in ('例。♨️','例、♨️','例ｗｗ♨️','例♨️。','例♨️ww'):
            self.assertTrue(surface_violations(phrase,tone='LIGHT_JOKE',genuine_laughter=True))
            self.assertFalse(surface_violations(phrase,verbatim=True))
        self.assertTrue(surface_violations('完了♨️',tone='SERIOUS'))
    def test_score_rollback(self):
        q=dict(question=1,prompt_row=1,answer_row=2,prediction_event_seq=2,answer_event_seq=3,prediction_display='甲',answer='乙',correct=False)
        q2=dict(q,question=2,prompt_row=4,answer_row=5,prediction_display='乙！',correct=True,prediction_event_seq=7,answer_event_seq=8)
        award=dict(id='A',confirmed_at=3,recognized=True)
        data=[q,q2];awards=[award,award]
        self.assertEqual(quiz_at(data,awards,3,1)['hits'],0)
        self.assertEqual(quiz_at(data,awards,4,1)['awaiting'],1)
        r=quiz_at(data,awards,5,1)
        self.assertEqual((r['hits'],r['inheritance_count'],r['block_scored']),(1,1,1))
        self.assertFalse(r['decisions'][-1]['exact_text'])
        self.assertEqual(quiz_at([dict(q,prediction_event_seq=None)],awards,3)['held'],1)
    def test_review_sources(self):
        setup=dict(type='SETTING',id='A')
        self.assertFalse(source_scope([setup])['A']['reported'])
        trail=[setup,dict(type='EXCERPT',id='A'),dict(type='REPORT',id='B')]
        self.assertFalse(source_scope(trail)['A']['primary'])
        data=source_scope(trail+[dict(type='PRIMARY',id='B')])
        self.assertFalse(data['A']['primary'])
        self.assertTrue(data['B']['primary'])
    def test_correction_transfer(self):
        for p in PRINCIPLES:
            issue=dict(id='A',principle=p)
            obs=dict(issue='A',turn_id='t1',conversation_id='c',different_context=True,applicable=True,
                before_hint=True,evidence_class='LIVE',available_at_first='record',final='回答',quote='答',
                sha256=sha256('回答'.encode()).hexdigest(),first_verdict='FAIL',reason='wrong premise')
            self.assertEqual(weekly_review([issue])['A']['reason'],'NO_OPPORTUNITY')
            self.assertEqual(weekly_review([issue],[dict(obs,before_hint=False)])['A']['reason'],'AFTER_HINT_ONLY')
            self.assertEqual(weekly_review([issue],[dict(obs,evidence_class='SYNTHETIC')])['A']['status'],'HOLD')
            rec=weekly_review([issue],[obs,obs,dict(obs,turn_id='t2',first_verdict='PASS')])['A']
            self.assertEqual((rec['status'],len(rec['attempts'])),('FAIL',2))
    def test_coordinate_isolation(self):
        cohort=[dict(case='A',coordinate=c,condition='HOLD',conversation=c,isolated=True,unseen=True,first=True,scope='FIVE_CANONS_ONLY',evidence_class='LIVE_SINGLE_TURN',model='demo',revision='test',environment='mock',turn_id=c,input='問',final='answer',sha256=sha256(b'answer').hexdigest(),isolation_evidence='demo') for c in COORDINATES]
        self.assertEqual(list(isolated_coverage(cohort).values()),['COMPLETE'])
        cohort[-1]['first']=False
        self.assertEqual(list(isolated_coverage(cohort).values()),['UNVERIFIED'])
    def test_explicit_readback_failure_states(self):
        data,n,v=vectors.synthetic()
        src,future=map(json.loads,data.splitlines())
        r=future['previous_preprocessing_receipt']
        r['readback_resolved_at_jst']=r.pop('readback_verified_at_jst')
        del r['readback_sha256']
        for state in ('MISMATCH','FAILED'):
            r['readback_state']=state
            report=audit(vectors.line(src)+vectors.line(future),n,v)
            self.assertEqual(report['sync'],'READBACK_'+state)
            self.assertEqual(report['order'],'PASS')
    def test_fixed_boot_record_and_partial_evidence(self):
        data,n,v=vectors.synthetic()
        src,future=map(json.loads,data.splitlines())
        future['previous_preprocessing_receipt']['status']='PARTIAL'
        self.assertEqual(audit(vectors.line(src)+vectors.line(future),n,v)['verdict'],'HOLD')
        src.update(user_verbatim='PEOS起動',typed_delta=dict(kind='BOOT_COMMAND',observed_response='FIXED_BOOT_LITERAL'))
        self.assertEqual(audit(vectors.line(src),n,v)['verdict'],'EXEMPT')
    def test_explicit_ingress_copy(self):
        data,n,v=vectors.synthetic()
        src,future=map(json.loads,data.splitlines())
        future['previous_preprocessing_receipt']['response_time_source']='INGRESS_COPY'
        self.assertEqual(audit(vectors.line(src)+vectors.line(future),n,v)['verdict'],'FAIL')
