"""offline draft path. It never changes the preserved answers or dispatches a message."""
from .progress import check_progress
from .quantities import check_quantities
from .stages import restoration
from .lineage import check_lineage
def review(draft,*,progress=None,numbers=None,summary=None,lineage=None):
    body=draft;changes=[];holds=[];checks=[]
    def add(name,out):
        nonlocal body
        checks.append(name)
        for src,dest in [('changes',changes),('holds',holds)]:
            dest.extend([dict(x,check=name)for x in out[src]])
        body=out['body']
    if progress is not None:add('progress',check_progress(body,progress))
    if numbers is not None:add('numbers',check_quantities(body,numbers))
    if lineage is not None:add('lineage',check_lineage(body,lineage))
    if summary is not None:add('stages',restoration(body,**summary))
    # Second pass on the assembled answer. No second edit of a previously
    # amended text. A changed span binding needs a fresh source alignment.
    stable=True
    for name,fn,ctx in [('progress',check_progress,progress),('numbers',check_quantities,numbers),
                        ('lineage',check_lineage,lineage),('stages',lambda t,c:restoration(t,**c),summary)]:
        if ctx is None:continue
        if name=='progress' and (ctx.get('span') or ctx.get('protected')) and body!=draft:
            holds.append(dict(check=name,reason='realign_offsets'));stable=False;continue
        again=fn(body,ctx)
        if again['body']!=body:
            stable=False;holds.append(dict(check=name,reason='unstable_draft'))
        for h in again['holds']:
            if not any(r['check']==name and r.get('reason')==h.get('reason') for r in holds):
                holds.append(dict(h,check=name))
    return dict(body=body,checks=checks,changes=changes,holds=holds,stable=stable,dispatch=False)
