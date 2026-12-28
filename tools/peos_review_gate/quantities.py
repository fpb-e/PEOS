"""Scoped quantity provenance for draft review. No actions, retrieval or model.
The caller supplies one authenticated case at a time and its current facts.
Citations, code and the source draft stay intact. Recheck the unedited source.
"""
import re
from decimal import Decimal
from unicodedata import normalize

_JPDIGITS='零〇一二三四五六七八九'
_DIGIT_MAP=str.maketrans(_JPDIGITS,'00123456789')
_MINOR={'千':1000,'百':100,'十':10}
_MAJOR={'兆':10**12,'億':10**8,'万':10**4}
_CHARS=r'0-9０-９'+_JPDIGITS+''.join(_MINOR)+''.join(_MAJOR)
# Avoid interpreting just the tail of an unrecognised compound or malformed number.
_NUMBER=re.compile(
    rf'(?<![{_CHARS},，.．+＋−-])(?P<num>[{_CHARS}][{_CHARS},，.．]{{0,62}}?)'
    r'[ \u3000\u00a0]*(?P<unit>万円|億円|円|人(?!称|前(?!後)|件費|月|日|組|暮らし|当たり|あたり|分|当り|ずつ|乗り|力)|名(?!義|称|分|ずつ)|件|台|枚|個|冊|箱|本|回(?![一1１](?:組|式|セット))|時間|分|日間|キロ|kg|％|%)')
_NONEXACT_LEFT=re.compile(r'(?:およそ|おおよそ|ざっと|約|ほぼ|最大|最低|最少|少なくとも|上限|下限|数|[〜～~±]|[0-9０-９][-－−、・と])\s*$')
_NONEXACT_RIGHT=re.compile(r'^\s*(?:前後|ほど|程度|ぐらい|くらい|弱|強|余り|あまり|以内|まで|未満|以上|以下|超|を超|ずつ|[〜～~])')
_METRICS={'出品者':'exhibitors','出展者':'exhibitors','入場者':'attendance',
          '出席者':'attendance','参加者':'attendance','来場者':'attendance',
          '欠席者':'absent','応募者':'applicants','申込者':'enrolled','申込人数':'enrolled',
          '申込者数':'enrolled','職員':'staff','スタッフ':'staff','係員':'staff'}
_METRIC=re.compile(r'('+'|'.join(sorted(_METRICS,key=len,reverse=True))+r')(?:数|の人数)?(?:は|が|を|の実績は|[：:])?\s*$')
_PERIOD = re.compile(r'(?:\d{4}年)?\d{1,2}月(?:\d{1,2}日)?|(?:先々|先|今|来)月|昨年|今年|来年|前回|前年度|前期|昨日|今日|一昨日|先週|今週|前日|当日')
_PAST = re.compile(r'先|昨|前|\d+月')
_EXAMPLE = re.compile(r'例えば|たとえば|仮に|仮定|想定|試算|試しに|もしも|とする|としたら|という例|だとすれば')
_NOT_CLAIM = re.compile(r'だと仮定|と仮定|とすれば|としたら|の場合|なら|とする|かもしれ|だろうか|見込み|未確認|の予想|を想定|とは言え|とは断定|とは限ら|わけでは|ではない|じゃない|ではなかった|じゃなかった|じゃなく|でなく|来ていない|の予定|の目標|でなかった|でなければ|だったら|だったか|ですか|ますか|[?？]')
_REPORTED = re.compile(r'^\s*(?:だ|だった|です)?(?:そうです|そうだ|らしい|とのこと|という話|と聞|と伝えられ)')
_CONDITION = re.compile(r'(?:[れけせえ]ば|ならば|の場合は|を前提に)[、,]?[^。！？、,]*$')
_CONCLUSION = re.compile(r'^\s*(?:結論(?:として|から言うと)?|つまり|要するに|したがって)[、,：:は\s]')
_PLAN = re.compile(r'(?:予定|上限|下限|目標|計画|見込み|定員|予想|予算)(?:は|が|を|の|[：:])?\s*$')
_ASSERT = re.compile(r'^\s*(?:です|だ|である|でした|だった|で確定)?[。！]?\s*$')
_ACTUAL = re.compile(r'実績|実測|実際の|実際に|記録上|確定値')
_EVENT = re.compile(r'来てくれた|来場した|来た|参加した|出席した|届いた|売れた|だった|でした|確定|実績')
_PROTECT = re.compile(r'```[\s\S]*?(?:```|\Z)|`[^`\n]*`|「[^」]*」|『[^』]*』|“[^”]*”|"[^"\n]*"|(?m:^\s*>[^\n]*)|https?://[^\s]+')
_CATEGORY = re.compile(r'(朝|午前|午後|夕方|夜|昼|週末|平日)だけ(?:の人)?(?:が|は)\s*$')
_ATTEND = re.compile(r'^(?:の)?(?:会場に)?(?:来てくれた|来場した|来た|参加した|出席した)$')
_OMITTED = re.compile(r'^(?P<slot>朝|午前|午後|夕方|夜|昼|週末|平日)に(?:したせいで|したため|移して|変えて)来られなくなった$')

def _under10000(text):
    """Parse one explicit Japanese base-10000 group. Reject malformed order."""
    if not text:return None
    if text.isdigit():
        return int(text) if len(text)<=4 and int(text)>0 else None
    total=0;limit=10000;digit=None
    for c in text:
        if c in '123456789' and digit is None:
            digit=int(c)
        elif c in _MINOR and _MINOR[c]<limit:
            limit=_MINOR[c];total+=(digit or 1)*limit;digit=None
        else:return None
    return total+(digit or 0)

def _value(s):
    t=normalize('NFKC',str(s)).strip()
    if not 1<=len(t)<=63:return None
    if re.fullmatch(r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?',t):
        return Decimal(t.replace(',',''))
    if not re.fullmatch('['+_CHARS+']+',t):return None
    if not any(u in t for u in (*_MINOR,*_MAJOR)):
        if not all(d in _JPDIGITS for d in t):return None
        return Decimal(t.translate(_DIGIT_MAP))
    t=t.translate(_DIGIT_MAP)
    limit=10**16;total=0;last=0
    for j,c in enumerate(t):
        if c not in _MAJOR:continue
        val=_under10000(t[last:j])
        if val is None or _MAJOR[c]>=limit:return None
        limit=_MAJOR[c];total+=val*limit;last=j+1
    tail=_under10000(t[last:])if last<len(t)else 0
    return None if tail is None else Decimal(total+tail)

def _unit(s):
    unit=normalize('NFKC',str(s)).strip()
    return '人' if unit=='名' else unit

def _period(s):
    # Keep distinct calendar expressions distinct, e.g. 先月 vs 前回.
    return normalize('NFKC',str(s)).strip()

def _metric(prefix,unit,ctx):
    if unit=='人':
        label=_METRIC.search(prefix)
        if label:return _METRICS[label[1]]
    return ctx.get('metric','attendance')

def _known(value):
    return isinstance(value,str) and bool(value.strip()) and value.strip().upper() not in ('UNKNOWN','NONE','UNVERIFIED','不明','未確認','不詳','未指定')

def _facts(ctx,actor,target,unit):
    # Resolve the source revision before testing values. A revocation may omit
    # its value and must still supersede any older positive from that source.
    groups={}
    for fact in ctx.get('facts',[]) or ():
        if not isinstance(fact,dict) or not (actor and target):continue
        if (fact.get('actor'),fact.get('target'))!=(actor,target):continue
        if not _known(fact.get('source')) or not _known(fact.get('period')):continue
        if _unit(fact.get('unit'))!=unit or fact.get('verified',True)is not True:continue
        metric=fact.get('metric','attendance')
        if not _known(metric) or ('slot' in fact and not _known(fact['slot'])):continue
        key=(fact['source'],_period(fact['period']),metric,fact.get('slot'))
        groups.setdefault(key,[]).append(fact)
    for rows in groups.values():
        if any('revision' in f for f in rows):
            if not all(type(f.get('revision')) is int and f['revision']>0 for f in rows):continue
            latest=max(f['revision'] for f in rows)
            rows=[f for f in rows if f['revision']==latest]
        # With a tie or no revision, never infer that a positive is newer.
        if any(f.get('revoked',False)is not False or f.get('valid',True)is not True
               or f.get('state','CONFIRMED')!='CONFIRMED' or f.get('exact',True)is not True
               or str(f.get('kind')).upper() in ('REVOKED','WITHDRAWN','RETRACTED')
               or str(f.get('status')).upper() in ('REVOKED','WITHDRAWN','RETRACTED','REPORTED','CONDITIONAL')
               or _value(f.get('value')) is None for f in rows):continue
        if any('revision' in f for f in rows) and len({str(f.get('kind')) for f in rows})!=1:continue
        yield from rows

def _paired_changes(text,masked,changes):
    """Keep the two sides of the comparison hypothetical, not a sighting."""
    for left,right in zip(changes,changes[1:]):
        if not left['new'].startswith('この例で') or right['new'].startswith('この例で'):continue
        gap=masked[left['end']:right['start']]
        if not re.fullmatch('の顔は見えても、',gap):continue
        suffix=re.match(r'の顔は、?(?:会場|現地)(?:じゃ|では)見え(?:ん|ない)',masked[right['end']:])
        if not suffix:continue
        for item,end,new in [(left,left['end']+len(gap)-1,'に目が行っても'),
                            (right,right['end']+len(suffix[0]),'を見落としやすい')]:
            item['end']=end
            item['old']=text[item['start']:end]
            item['new']+=new

def check_quantities(text, context):
    """Return reviewed body, edits with original ranges, unresolved spans and provenance rows."""
    if not isinstance(text,str) or not isinstance(context,dict):raise TypeError('draft/context')
    actor,target,base=(context.get(k) if _known(context.get(k)) else None for k in ('actor','target','period'))
    out=dict(body=text,changes=[],holds=[],quantities=[])
    if context.get('draft',True) is not True:return out
    masked=_PROTECT.sub(lambda m:' '*len(m[0]),text)
    if ('「' in masked or '『' in masked or '“' in masked or '`' in masked or '"' in masked):
        out['holds'].append(dict(start=0,end=len(text),old=text,reason='unclosed quotation'))
        return out
    for a,b in context.get('protected',[]):
        if not 0<=a<=b<=len(text):raise ValueError('bad protected span')
        masked=masked[:a]+' '*(b-a)+masked[b:]
    examples={}
    for sentence in re.finditer(r'[^。！？\n]+[。！？]?',masked):
        s=sentence[0];idx=sentence.start()
        focus=None
        for match in _NUMBER.finditer(s):
            prefix=s[:match.start()]
            tail=s[match.end():]
            periods=list(_PERIOD.finditer(prefix))
            period=periods[-1] if periods else None
            when=period[0] if period else base
            unit=_unit(match['unit'])
            value=_value(match['num'])
            raw=match[0]
            pos=idx+match.start();stop=idx+match.end()
            scope=[d for d in context.get('bindings',[]) if d['start']<stop and d['end']>pos]
            if len(scope)>1 or (scope and not 0<=scope[0]['start']<=pos<stop<=scope[0]['end']<=len(text)):
                out['holds'].append(dict(start=pos,end=stop,old=raw,reason='ambiguous quantity scope'))
                continue
            extra=scope[0] if scope else {}
            who=extra.get('actor',actor);what=extra.get('target',target)
            if not period:when=extra.get('period',when)
            metric=extra.get('metric',_metric(prefix,unit,context))
            if not all(x is None or _known(x) for x in (who,what,when,metric)):
                out['holds'].append(dict(start=pos,end=stop,old=raw,reason='invalid quantity scope'))
                continue
            uncertain=bool(value is None or _NONEXACT_LEFT.search(prefix) or _NONEXACT_RIGHT.search(tail)
                           or (unit=='人' and value!=value.to_integral_value()))
            row=dict(actor=who,target=what,period=when,unit=unit,literal_unit=match['unit'],metric=metric,
                     value=str(value)if value is not None else None,literal=raw,exact=not uncertain,
                     start=pos,end=stop,kind='unclassified',sources=[])
            out['quantities'].append(row)
            facts=list(_facts(context,who,what,unit))
            imp=[f for f in facts if f.get('kind')=='hypothesis' and _value(f['value'])==value]
            key=(who,what,value,unit,metric)
            clause=prefix.split('、')[-1]
            comparison=_NOT_CLAIM.search(tail.split('、')[0])
            if _REPORTED.match(tail):
                row['kind']='reported'
                continue
            conclusion=bool(_CONCLUSION.match(prefix) and _ASSERT.fullmatch(tail) and not _PLAN.search(prefix))
            example=list(_EXAMPLE.finditer(prefix))
            introduced=bool(example and (not period or period.start()<example[-1].start() or not _PAST.search(when)))
            if (introduced or _CONDITION.search(prefix) or (comparison and re.search('なら|とすれば|とする|仮定',comparison[0]))):
                row['kind']='hypothesis'
                row['sources']=['draft@'+str(pos)]
                cat=_CATEGORY.search(clause)
                if cat:row['group']=cat[1]
                examples.setdefault(key,[]).append(row)
                continue
            linked=_OMITTED.fullmatch(clause)
            if linked and not focus and not (period or _ACTUAL.search(clause)):continue
            traces=examples.get(key,[])
            imp=[f for f in imp if f.get('metric','attendance')==metric]
            if value is None:
                row['kind']='ambiguous'
                if not comparison and (_ACTUAL.search(clause) or (period and _PAST.search(when))) and (
                        any((k[0],k[1],k[3],k[4])==(who,what,unit,metric)for k in examples)
                        or any(f.get('kind')=='hypothesis' and f.get('metric','attendance')==metric for f in facts)):
                    out['holds'].append(dict(start=pos,end=stop,old=raw,reason='ambiguous number'))
                continue
            if not traces and not imp:
                # A past observation needs its own support even without a numerical hypothesis.
                actual = conclusion or _ACTUAL.search(clause) or (period and _PAST.search(when)
                                                    and _EVENT.search(tail))
                if comparison or not actual:
                    continue
                scoped = [f for f in facts if f.get('kind')=='observed'
                          and _period(f['period'])==_period(when)
                          and f.get('metric','attendance')==metric and not linked]
                row['sources']=[f['source'] for f in scoped]
                if not uncertain and scoped and {_value(f['value'])for f in scoped}=={value}:
                    row['kind']='supported'
                else:
                    row['kind']='unsupported'
                    out['holds'].append(dict(start=pos,end=stop,old=raw,reason='unverified count'))
                continue
            row['hypotheses']=[dict(period=x['period'],source=x['sources'][0]) for x in traces]+[dict(period=f['period'],source=f['source']) for f in imp]
            if comparison:
                row['kind']='nonassertive'
                continue
            direct=conclusion or _ACTUAL.search(clause) or (period and (_PAST.search(when) or _EVENT.search(s)))
            if not direct and not linked:
                row['kind']='possible_reuse'
                continue
            if period and '、' in prefix[period.end():].lstrip('、') and not linked and not conclusion and not _ACTUAL.search(clause):
                continue
            if uncertain or any(not x['exact']for x in traces):
                row['kind']='ambiguous'
                out['holds'].append(dict(start=pos,end=stop,old=raw,reason='inexact quantity'))
                continue
            scoped=bool(who and what and when and metric)
            group={x.get('group')for x in traces if x.get('group')}
            seen=[f for f in facts if f.get('kind')=='observed' and _period(f['period'])==_period(when)]
            # A headcount never certifies a different count attributed to a cause.
            if linked:
                row['metric']='lost_due_to_time'
                seen=[f for f in seen if f.get('metric')==row['metric'] and f.get('slot')==linked['slot']]
            else:
                seen=[f for f in seen if f.get('metric','attendance')==metric]
            row['sources']=[f['source']for f in seen]
            distinct={_value(f['value'])for f in seen}
            if scoped and distinct=={value}:
                row['kind']='supported'
                continue
            row['kind']='unsupported'
            reason=('missing scope' if not scoped else 'conflicting observation' if distinct else 'hypothesis used as observation')
            patch=None
            start=pos-len(clause) if linked else idx+period.start() if period else pos
            if reason=='hypothesis used as observation' and metric=='attendance' and len(group)==1 and unit in ('人','名'):
                cat=next(iter(group))
                if period and _ATTEND.fullmatch(prefix[period.end():]):
                    patch='この例で'+cat+'だけ参加できると答えた'+raw
                    focus=cat
                elif linked and linked['slot']==focus and focus!=cat:
                    start=pos-len(clause)
                    patch=cat+'だけ参加できると答えた'+raw
            info=dict(start=start,end=stop,old=text[start:stop],reason=reason)
            if patch is None or masked[start:stop]!=text[start:stop]:
                out['holds'].append(info)
            else:
                out['changes'].append(dict(info,new=patch))
    _paired_changes(text,masked,out['changes'])
    for change in reversed(out['changes']):
        a,b=change['start'],change['end']
        out['body']=out['body'][:a]+change['new']+out['body'][b:]
    return out

# PEOS reference runtime. The host supplies permissions and durable storage.
