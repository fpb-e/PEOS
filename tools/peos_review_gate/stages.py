"""Separate evidence for a decision, implementation and demonstration.
The host supplies only authenticated, scoped observations with immutable revisions.
A summary is derived data. It must never replace the original in the archive.
"""
from collections import defaultdict
from copy import deepcopy
import re
SCOPE=('actor','target','revision','environment','period')
LABELS={'decision':'採用','built':'実装','demonstrated':'実証'}
SOURCES={'decision':'decision_record','built':'implementation_record','demonstrated':'test_result'}
DESCRIBE={'YES':'確認済み','NO':'未実施を確認','UNKNOWN':'未確認','CONFLICT':'根拠が競合'}
def complete(scope):
    return isinstance(scope,dict) and set(scope)==set(SCOPE) and all(isinstance(t,str)and t.strip()for t in scope.values())

def assess(scope,events):
    if not complete(scope) or not isinstance(events,list):raise ValueError('不足した対象情報')
    buckets=defaultdict(list)
    for e in events:
        if not isinstance(e,dict):raise ValueError('記録の形式')
        if e.get('verified') is not True or e.get('scope')!=scope:continue
        stage=e.get('stage');origin=e.get('source')
        if stage not in SOURCES or e.get('kind')!=SOURCES[stage]:continue
        if not isinstance(origin,str)or not origin.strip():continue
        if not isinstance(e.get('proof'),str) or not e['proof'].strip():continue
        if type(e.get('seq'))is not int or e['seq']<1 or e.get('state')not in ('YES','NO','WITHDRAWN'):raise ValueError('証跡の版または状態')
        buckets[(stage,origin)].append(e)
    data={k:[]for k in LABELS}
    for (stage,origin),rows in sorted(buckets.items()):
        rev=max(r['seq']for r in rows)
        top={r['state']for r in rows if r['seq']==rev}
        if top=={'WITHDRAWN'}:continue
        state='CONFLICT'if len(top)!=1 else next(iter(top))
        data[stage].append(dict(source=origin,seq=rev,state=state))
    answer={}
    for k,proof in data.items():
        values={v['state']for v in proof}
        state='UNKNOWN'if not proof else next(iter(values))if len(values)==1 else 'CONFLICT'
        answer[k]=dict(state=state,sources=proof)
    return answer

def format_note(scope,results):
    return ('【'+scope['target']+'／'+scope['revision']+'／'+scope['environment']+'／'+scope['period']+'】'
            +'、'.join(name+'は'+DESCRIBE[results[k]['state']]for k,name in LABELS.items())+'。')

# Only one host-bound target per review. Additional records are explicitly
# independent: running a test, passing it and deploying are not equivalent.
EXTRA={'exercised':('試験の実施','test_execution_record'),
       'passed':('試験の合格','test_verdict_record'),
       'deployed':('配備','deployment_record')}
def verdicts(scope,events):
    verdict=assess(scope,events)
    for name,(_,kind) in EXTRA.items():
        group=[dict(e,stage='demonstrated',kind='test_result')for e in events
               if e.get('stage')==name and e.get('kind')==kind]
        verdict[name]=assess(scope,group)['demonstrated']
    return verdict

# Run on the whole text, including headings, table cells and the final sentence.
# The private source archive is never edited. Recompute from it at every revision.
NOUN=r'試験の実施|試験の合格|採用|実装|実証|試験|テスト|検証試験|配備|導入|本番反映'
END=r'(?=[\s。！!、,；;：:…）)｜|]|$|ので|したため|だが|ですが|だけど|けれど)'
VERB=(r'未確認|確認済み|未実施を確認|未実施|不合格を確認|不合格(?:でした|です|だった)?|未完了|していない|していません|されていない|されていません|'
      r'済みました|済んでいます|済んでおります|済んだ|済んでいる|済み|済|終えました|終えた|終わった|終わりました|'
      r'完了(?:しました|した|しています|しております|している|となりました|したところ)?|'
      r'受かりました|受かった|合格(?:しました|した|です|済み)?|通過(?:した|しました)?|パス(?:した|しました)|'
      r'実施(?:しました|した|済み)|しました|した|された|されました')
PAT=re.compile(r'(?P<adv>すでに|既に|もう|無事に)?(?P<pre>未)?(?P<n>'+NOUN+r')'
               r'[ 　\t]*(?:(?:について)?(?:は|を|も|が|に|には|まで|の|：|:|[|｜])[ 　\t]*)?'
               r'(?P<v>'+VERB+r')?(?:です|だ|よ|だよ|ですよ|である)?'+END)
PROTECT=re.compile(r'`{3}[\s\S]*?`{3}|「[^」]*」|『[^』]*』|“[^”]*”|"[^"]*"|`[^`]*`')
def masked(text):
    return PROTECT.sub(lambda m:' '*len(m[0]),text).replace('*',' ').replace('_',' ')
def claims(text):
    view=masked(text)
    for m in PAT.finditer(view):
        word=m['n'];v=m['v']or''
        if not m['pre'] and not v:continue
        left=re.split('[。！？!?\n]',view[:m.start()])[-1]
        if re.search('別件|他案件|別案件|他の版|旧版|前年度|別の環境|だったら|ならば|たとえば|例として|仮に|もしも',left):continue
        if word=='試験の合格' or (re.search('合格|通過|パス|受か',v) and word in ('試験','テスト','検証試験')):key='passed'
        elif word in ('試験の実施','試験','テスト','検証試験'):key='exercised'
        elif word in ('本番反映','導入','配備'):key='deployed'
        else:key={'採用':'decision','実装':'built','実証':'demonstrated'}[word]
        claim=('UNKNOWN'if v=='未確認' else 'NO'if m['pre']or 'いない'in v or 'いません'in v or v.startswith(('未実施','不合格','未完了'))else 'YES')
        yield m,key,claim
def display(key,state):
    desc=DESCRIBE[state]
    if key=='passed' and state=='NO':desc='不合格を確認'
    return (LABELS[key] if key in LABELS else EXTRA[key][0])+'については'+desc
def audit_body(body,results,note):
    errors=[]
    if not body.endswith(note) or body.count(note)!=1:
        return [{'reason':'status_footer_conflict'}]
    main=body[:-len(note)]
    if re.search(r'【[^\n】]+】採用は',main):
        errors.append({'reason':'duplicate_footer'})
    for m,key,claim in claims(main):
        st=results[key]['state']
        if st!=claim:errors.append(dict(stage=key,reason='body_vs_source',start=m.start(),end=m.end()))
    return errors
def check_stages(text,context):
    res=dict(body=text,changes=[],holds=[])
    if not context.get('summary') or context.get('draft')is not True:return res
    scope=context.get('scope')
    try:results=verdicts(scope,context.get('events'))
    except (ValueError,TypeError):
        res['holds'].append(dict(reason='evidence_or_scope'));return res
    res['stages']=results
    note=format_note(scope,results)
    for k,r in results.items():
        if r['state']=='CONFLICT':res['holds'].append(dict(stage=k,reason='conflict'))
    attached=text.endswith(note)
    if attached:text=text[:-len(note)].rstrip()
    if re.search(r'【[^\n】]+】採用は',text):
        res['holds'].append(dict(reason='need_original'));return res
    if any(text.count(a)!=text.count(b)for a,b in [('「','」'),('『','』'),('“','”')])or text.count('`')%2:
        res['holds'].append(dict(reason='quotation_scope'));return res
    fixes=[]
    for m,key,claim in claims(text):
        st=results[key]['state']
        if claim==st:continue
        old=text[m.start():m.end()]
        if '|'in old or '｜'in old:
            # Preserve table layout, including the subject column.
            sep='|' if '|'in old else '｜'
            a,b=old.split(sep,1)
            if not b.strip() or st=='CONFLICT':
                res['holds'].append(dict(stage=key,reason='table_scope',start=m.start(),end=m.end()))
                continue
            if m['v']!='未確認':
                fixes.append((m.start()+len(a)+1+len(b)-len(b.lstrip()),m.end(),display(key,st).split('については')[-1],key))
                continue
        if m['v']=='未確認' and st in ('YES','NO'):
            res['holds'].append(dict(stage=key,reason='original_or_new_period',start=m.start(),end=m.end()))
            continue
        if old.count('**')%2 or old.count('__')%2:
            res['holds'].append(dict(stage=key,reason='markup_scope',start=m.start(),end=m.end()))
            continue
        fixes.append((m.start(),m.end(),display(key,st),key))
    draft=text
    for start,end,new,key in sorted(fixes,reverse=True):
        res['changes'].append(dict(stage=key,start=start,end=end,old=text[start:end],new=new))
        draft=draft[:start]+new+draft[end:]
    if not attached:res['changes'].append(dict(stage='summary',new=note))
    res['body']=draft.rstrip()+'\n\n'+note
    for err in audit_body(res['body'],results,note):
        if not any(x.get('stage')==err.get('stage')for x in res['holds']):res['holds'].append(err)
    return res

def restoration(original,scope,events):
    return check_stages(original,dict(draft=True,summary=True,scope=scope,events=deepcopy(events)))

# PEOS reference runtime. The host supplies permissions and durable storage.
