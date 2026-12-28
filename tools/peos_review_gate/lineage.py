"""Scoped evidence available to a draft in one scope. Never infer a metric from its proxy.
A caller can also use resolve() with structured claims not covered by the adapter.
"""
import re
from .stages import masked
METRICS={'出品点数':('出品者数','出品者','出し手','出せる人','出品できる人'),
         '注文数':('購入者数','購入者','注文者数','注文者'),
         '閲覧数':('閲覧者数','閲覧者','読者数','読者')}
def resolve(ctx,subject,predicate):
    """Use the latest checked revision for each source in this exact scope."""
    scope=ctx['scope']
    if not isinstance(scope,dict) or any(not isinstance(scope.get(k),str) or not scope[k].strip()
        for k in ('actor','case','period','target')):return 'INVALID',[]
    bucket={}
    for e in ctx['events']:
        if not isinstance(e,dict) or e.get('verified') is not True or e.get('scope')!=scope:continue
        if (e.get('subject'),e.get('predicate'))!=(subject,predicate):continue
        if not all(isinstance(e.get(k),str)and e[k].strip() for k in ['source','proof']):continue
        rev=e.get('revision')
        if type(rev)!=int or rev<1:return 'INVALID',[]
        bucket.setdefault(e['source'],[]).append((rev,e.get('state')))
    active=[]
    for name,rows in sorted(bucket.items()):
        top=max(rev for rev,v in rows)
        if any(not isinstance(v,str)for rev,v in rows if rev==top):return 'INVALID',active
        for state in sorted({v for rev,v in rows if rev==top}):
            active.append(dict(source=name,revision=top,state=state))
    states=set(x['state'] for x in active)
    if states-{'CONFIRMED','DENIED','WITHDRAWN','REPORTED','CONDITIONAL','UNKNOWN'}:return 'INVALID',active
    for name in bucket:
        if sum(x['source']==name for x in active)>1:return 'CONFLICT',active
    if {'CONFIRMED','DENIED'}<=states:return 'CONFLICT',active
    for s in ('DENIED','CONFIRMED','REPORTED','CONDITIONAL'):
        if s in states:return s,active
    return 'UNKNOWN',active

def check_lineage(text,ctx):
    out=dict(body=text,changes=[],holds=[],trace=[])
    if ctx.get('draft')is False:return out
    if ctx.get('draft')is not True or not isinstance(ctx.get('claims'),list) or not isinstance(ctx.get('scope'),dict) or not isinstance(ctx.get('events'),list):
        out['holds'].append(dict(reason='missing_scope'));return out
    if any(text.count(a)!=text.count(b) for a,b in [('「','」'),('『','』'),('“','”')]):
        out['holds'].append(dict(reason='quotation_scope'));return out
    view=masked(text)
    seen=set()
    for subject,predicate in ctx['claims']:
        if predicate=='無料' and isinstance(subject,str) and subject:
            pattern=re.escape(subject)+r'(?:は|が)(?:無料|料金不要)(?:なのは(?:確かに)?魅力だけど、(?:無料で)?|です|だ|である)?'
        elif predicate=='増加' and subject in METRICS:
            pattern=r'(?:せっかく)?(?P<term>'+'|'.join(METRICS[subject])+r')(?:が|も|は)(?:増えた|増加した|倍増した)(?:のに、)?'
        else:
            out['holds'].append(dict(reason='structured_review_required',subject=subject));continue
        for m in re.finditer(pattern,view):
            start,end=m.span();old=text[start:end]
            if (start,end) in seen:continue
            left=re.split(r'[。！？?!\n]',view[:start])[-1]
            if re.search('別件|先月|他地域|前年度|仮に|もしも|とすれば|場合は',left):continue
            tail=view[end:]
            if not re.match(r'[\s。！!、,]|$',tail)and not old.endswith(('、','で')):continue
            if re.match(r'(?:か|とは|なら|と聞|との|とされ|のでは|では|という|として|からと|と仮定|らしい|見込み)',tail):continue
            seen.add((start,end))
            # More people able to sell is not even the same quantity as actual sellers.
            key=subject if predicate=='無料' else m['term']
            state,sources=resolve(ctx,key,predicate)
            meta=dict(start=start,end=end,old=old,subject=key,predicate=predicate,state=state,sources=sources)
            out['trace'].append(meta)
            if state=='CONFIRMED':continue
            if state in ('DENIED','INVALID','CONFLICT'):
                out['holds'].append(dict(meta,reason=state));continue
            if predicate=='無料':
                if '魅力だけど' in old:
                    new=('比較案の説明どおり' if any(x['source']=='比較案' and x['state']=='REPORTED' for x in sources) else '仮に')+key+'が無料なら、'
                elif state=='REPORTED':new=key+'が無料だという話の裏付けは未確認'
                elif state=='CONDITIONAL':new=key+'が無料というのは仮定'
                else:new=key+'が無料かは未確認'
            elif old.endswith('のに、'):new='仮に'+key+'が増えたのなら、'
            else:new=key+'が増えたかは未確認'
            out['changes'].append(dict(meta,new=new))
    for x in sorted(out['changes'],key=lambda r:-r['start']):
        out['body']=out['body'][:x['start']]+x['new']+out['body'][x['end']:]
    return out

# PEOS reference runtime. The host supplies permissions and durable storage.
