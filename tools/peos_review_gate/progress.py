"""Check generated Japanese status statements against scoped observations.
Evidence is a host-verified, versioned status snapshot, never a question, proposed
answer or approval. This module cannot implement the host's identity verification.
"""
import re
from copy import deepcopy

KEYS = ('actor', 'case', 'target', 'task', 'period', 'run')
STATES = ('UNKNOWN','NOT_STARTED','IN_PROGRESS','DONE','RETRACTED')
COUNT = ('実人数','実際の人数','実際の参加人数','実際の来場者数','実際の出席者数','実際の来場人数')
TASKS = ('確認','照合','調査','審査','集計','点検','検品','検査','検証','再確認','再検証','発送','送信','配送','登録','修正','更新','復旧','移行','実装','突合','突き合わせ','検討','閲読')
QUOTATION = re.compile(r'```[\s\S]*?```|`[^`\n]*`|「[^」]*」|『[^』]*』|“[^”]*”|"[^"\n]*"|^\s*>[^\n]*',re.M)
PROPOSAL = re.compile(r'\s*と(?:書く|記す|記載(?:する|します)|報告(?:する|します)|記録(?:する|します)|書こう|書きます)(?=[。\n、よね]|のが|$)')
DRAFT_PREFIX = re.compile(r'(?:なら|案文|記載案|報告案|草案|書くなら|提案)[：:\s]*$')
def valid_scope(scope):
    return (isinstance(scope,dict) and all(isinstance(scope.get(k),str)
            and scope[k].strip() for k in KEYS) and scope['task'] in TASKS)

def resolve(scope,events,floor):
    """Latest matching snapshot wins. A retraction revokes an older snapshot."""
    if type(floor)!=int or floor<0 or not isinstance(events,(list,tuple)):
        return 'INVALID_HISTORY',None,[]
    accepted=[]
    for e in events:
        if not isinstance(e,dict) or e.get('scope')!=scope or e.get('verified') is not True:
            continue
        if (type(e.get('revision'))!=int or e['revision']<1 or e.get('status') not in STATES
            or type(e.get('source'))!=str or not e['source'].strip()):
            return 'INVALID_EVIDENCE',None,[]
        accepted.append(e)
    revision=max((e['revision'] for e in accepted),default=0)
    if revision<floor:return 'STALE_OR_MISSING',revision,[]
    latest=[e for e in accepted if e['revision']==revision]
    sources=sorted(set(e['source'] for e in latest))
    statuses=set(e['status']for e in latest)
    if len(statuses)>1:return 'CONFLICT',revision,sources
    status=next(iter(statuses),'UNKNOWN')
    return ('UNKNOWN' if status=='RETRACTED' else status),revision,sources

# Clause roles: optional scoped actor, target, intervening adverbials,
# task, aspect. Tense, quoted text, and intent do not supply progress.
INTRO = r'(?:なお|現時点では?|今のところ|現段階では?|現在(?:も|は)?|ただいま|只今|いま|今|目下|ただ今|引き続き|まだ|すでに|既に)'
PAUSE = r'[、, 　]*'
ADVERB = r'(?:' + INTRO + PAUSE + r'){0,2}'
BOUNDARY = re.compile(r'(?:^|[。！？!?、,\n（(「『：:／\s]|\*\*|__)'+ADVERB+r'$')
END = r'(?=(?:だよ|ですよ|だね|ですね|です|だ|よ|ね)?(?:\*\*|__)?(?:[。\n」』）)、,！!]|$))'
HYPOTHETICAL = re.compile('もし|仮に|たとえば|例えば|仮定|とすれば|だったら|としたら|仮の例|想定上')
OTHER = re.compile(r'別件|他の案件|他社|昨夜|昨日|先週|先月|昨年|去年|当時|過去の|前回|先ほど|翌日|明日|今後|未来|来週|来月|来年|これから')
ACTION_END = r'(?:てるところ|ているところ|ている最中|ている途中|ている|てる|ております|てます|ています|ておる|ている真っ最中|ている段階|ておられます|ていらっしゃる)'
POLITE = re.compile('ています|ております|てます|ました|ません|ておられます')

def alternatives(values):
    return '(?:'+'|'.join(map(re.escape,sorted(values,key=lambda v:(-len(v),v))))+')'

def phrases(scope):
    target=scope['target'];verb=scope['task']
    nouns=COUNT if target in COUNT else (target,)
    actor=re.escape(scope['actor'])
    task=re.escape(verb)
    # Explicit actors are never inferred from a different role. An omitted
    # actor is meaningful only within the supplied span for that case.
    performer=r'(?:'+actor+r'(?:が|では|は|にて|の方で|で)|'+actor+r'による)'
    initial=r'(?:(?P<front>'+performer+r')'+PAUSE+ADVERB+r')?'
    link=r'(?:について(?:は|も)?|に関して(?:は|も)?|は|を|の|も|[：:])'
    middle=PAUSE+ADVERB+r'(?:(?P<inner>'+performer+r')'+PAUSE+ADVERB+')?'
    noun=r'(?P<noun>'+alternatives(nouns)+')'
    action=task+r'(?:作業|の作業|の手続き)?'
    flow=action+r'(?:中|が進行中|(?:を|は)?'+ADVERB+r'(?:し|進め|続け|行っ|実施し|進行し)'+ACTION_END+r')'
    flow+=r'|'+action+r'に(?:取りかかっ|取り掛かっ)'+ACTION_END
    if verb in ('照合','突合','突き合わせ'):
        flow+=r'|突き合わせ'+ACTION_END
    if verb=='確認' and target in COUNT:
        # An explicit 調査 remains a different task. This synonym only covers
        # asking a bound actor to find the actual headcount.
        flow+=r'|調べ'+ACTION_END
    inactive=task+r'(?:未着手|は未着手|に未着手|には未着手|には着手していない|には着手していません)'
    done=action+r'(?:済み?|(?:は|が)?完了(?:しました|した|しております|しています)?|しました|した|(?:を)?終え(?:た|ました))'
    done+=r'|'+action+r'(?:が|は|も)?(?:済みました|済んだ|済んでいます|終わりました|終わった)'
    if verb in ('照合','突合','突き合わせ'):
        done+=r'|突き合わせ(?:た|ました)'
    unknown=task+r'(?:状況は未確認|の進捗は未確認)'
    if verb=='確認':unknown+='|未確認';inactive+='|未着手'
    forms={'IN_PROGRESS':flow,'NOT_STARTED':inactive,'DONE':done,'UNKNOWN':unknown}
    predicate='(?:'+'|'.join('(?P<'+k+'>'+v+')'for k,v in forms.items())+')'
    return re.compile(initial+noun+link+middle+predicate+END)

def different_frame(left,scope):
    if HYPOTHETICAL.search(left):return True
    # Leave past/future and other cases to a separately scoped review.
    if OTHER.search(left):return True
    # A different actor followed by a comma must not become an implicit
    # subject, e.g. "他班が、実人数を確認中".
    prev=re.split(r'[、,]',left)
    for phrase in prev[:-1]:
        head=phrase.strip(' *　')
        if not head or re.fullmatch(INTRO,head):continue
        if head.endswith(('班で','係で','組で','部で','課で','チームで')) and head!=scope['actor']+'で':
            return True
        if head.endswith(('が','では','は','による','の方で')):
            return True
    return False

def exclusions(text,context):
    spans=[]
    for m in QUOTATION.finditer(text):
        if (m[0].startswith('「') and PROPOSAL.match(text[m.end():])
                and DRAFT_PREFIX.search(text[:m.start()])):
            # Inspect proposed output, leaving embedded quotations untouched.
            spans.extend((m.start()+1+n.start(),m.start()+1+n.end())
                         for n in QUOTATION.finditer(m[0][1:-1]))
        else:spans.append(m.span())
    # Treat an unclosed quotation as protected through the end of its line.
    for m in re.finditer(r'「[^」\n]*$|『[^』\n]*$|“[^”\n]*$',text,re.M):
        if not any(a<=m.start()<b for a,b in spans):spans.append(m.span())
    for pair in context.get('protected',[]):
        if not (isinstance(pair,(list,tuple)) and len(pair)==2 and
                all(type(a)is int for a in pair) and 0<=pair[0]<=pair[1]<=len(text)):
            raise ValueError('protected')
        spans.append(tuple(pair))
    return spans

def render(noun,verb,state):
    return noun+{
        'UNKNOWN':'は未確認' if verb=='確認' else 'の'+verb+'状況は未確認',
        'NOT_STARTED':'の'+verb+'は未着手',
        'IN_PROGRESS':'は'+verb+'中',
        'DONE':'は'+verb+'済み',
    }[state]

def check_progress(text, context):
    """Pure review of a single host-designated draft scope. Offsets are codepoints.
    Never dispatch a held span; the caller handles independent claims separately.
    """
    if not isinstance(text,str) or not isinstance(context,dict):raise TypeError('draft/context')
    out=dict(body=text,changes=[],holds=[])
    if context.get('draft') is False:return out
    scope=context.get('scope')
    if context.get('draft') is not True or not valid_scope(scope):
        out['holds'].append(dict(reason='MISSING_BINDING'));return out
    span=context.get('span',[0,len(text)])
    if not (isinstance(span,(list,tuple)) and len(span)==2 and all(type(i)==int for i in span)
            and 0<=span[0]<=span[1]<=len(text)):
        out['holds'].append(dict(reason='INVALID_SPAN'));return out
    status,revision,sources=resolve(scope,context.get('events',[]),context.get('floor',0))
    try:protected=exclusions(text,context)
    except (TypeError,ValueError):
        out['holds'].append(dict(reason='INVALID_PROTECTED_SPAN'));return out
    reading=scope['task']=='閲読'
    if reading:
        # The host must bind an omitted object to this exact passage.
        # Never equate status of delivery with status of reading.
        actor=re.escape(scope['actor'])
        obj=re.escape(scope['target'])+r'(?:を|は|も)'
        if context.get('omitted_target') == scope['target']:
            obj='(?:'+obj+')?'
        pattern=re.compile(actor+r'(?:は|が)'+PAUSE+r'(?:もう|既に|すでに)?'+PAUSE+obj+PAUSE+
                           r'(?:もう|既に|すでに)?(?P<DONE>既読|目を通し(?:た|ました)|読んだ|読みました)'+END)
    else:
        pattern=phrases(scope)
    for m in pattern.finditer(text):
        lo,hi=m.span()
        if lo<span[0] or hi>span[1] or any(a<hi and lo<b for a,b in protected):continue
        prefix=text[span[0]:lo]
        if not BOUNDARY.search(prefix):continue
        left=re.split(r'[。！？!?\n「」]',prefix)[-1]
        if different_frame(left,scope):continue
        if re.match(r'[、,]\s*(?:という|とは|との|かどうか|のでは|なら|と仮定|と聞|と伝)',text[hi:]):continue
        original=m.lastgroup
        mark=dict(start=lo,end=hi,old=m[0],claimed=original,status=status,revision=revision,sources=sources)
        if status not in STATES:
            out['holds'].append(dict(mark,reason=status));continue
        if status!=original and reading:
            actor,noun=scope['actor'],scope['target']
            new={'NOT_STARTED':actor+'は'+noun+'がまだ未読',
                 'UNKNOWN':actor+'が'+noun+'を読んだかは未確認',
                 'IN_PROGRESS':actor+'は'+noun+'をまだ読んでいる途中'}[status]
            if text[hi:].startswith('よ'):new+='だ'
            out['changes'].append(dict(mark,new=new))
        elif status!=original:
            noun=m['noun'];task=scope['task']
            new=render(noun,task,status)
            if m['front'] or m['inner']:
                if status=='UNKNOWN':
                    new=scope['actor']+'による'+noun+'の'+task+'状況は未確認'
                else:
                    tail={'NOT_STARTED':'は未着手','IN_PROGRESS':'は進行中','DONE':'は完了'}[status]
                    new=scope['actor']+'による'+noun+'の'+task+tail
            if context.get('polite') is True and POLITE.search(m[0]) and not text[hi:].startswith('です'):new+='です'
            out['changes'].append(dict(mark,new=new))
    for edit in reversed(out['changes']):
        lo,hi=edit['start'],edit['end']
        out['body']=out['body'][:lo]+edit['new']+out['body'][hi:]
    return out

class ProgressReview:
    """In-process evidence subscriber. The original is immutable across edits.
    Production durability and delivery belong to the external receipt archive.
    """
    def __init__(self,original,context):
        self.original=original
        self.context=deepcopy(context)
        self.context.setdefault('events',[])
        self.view=check_progress(original,self.context)
        self.last=self.view['body'] if not self.view['holds']else None
    def on_evidence(self,event):
        self.context['events'].append(deepcopy(event))
        self.view=check_progress(self.original,self.context)
        changed=not self.view['holds'] and self.last!=self.view['body']
        if changed:self.last=self.view['body']
        return dict(deepcopy(self.view),notify=changed)

# PEOS reference runtime. The host supplies permissions and durable storage.
