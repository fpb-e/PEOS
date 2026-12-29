/* Supply this wrapper to the FULL host on every process, including first enrollment.
   The authenticated host supplies options. Only an exact named checkpoint in its
   pinned directory may be read or updated. No automatic retry on a failed write. */
(function libraryHost(tools, options) {
  const { io, skill, folder, folderId, name, enroll=false, report=()=>{} }=options;
  let pinned=options.fileId, floor=options.minimumVersion??0;
  const ok=(test,msg)=>{if(!test)throw Error(msg)};
  const valid=p=>typeof p==='string' && /^\/[\w.\/-]+$/.test(p) &&
        !p.split('/').some(x=>x==='..'||x==='.') && !p.endsWith('/');
  const num=n=>Number.isSafeInteger(n)&&n>=0;
  const str=v=>typeof v==='string'&&v.trim()===v&&!!v;
  ok(valid(io)&&valid(skill)&&str(folderId)&&/^\/[\w.\/-]+$/.test(folder)&&
    /^[a-f0-9]{64}\.checkpoint$/.test(name)&&num(floor)&&
    ((enroll===true&&!pinned)||(enroll===false&&str(pinned))), 'unbound checkpoint host');
  const body=r=>{
    ok(!r.isError,'Library operation failed');
    const x=r.structuredContent??JSON.parse(r.content[0].text);
    return x.structuredContent??x;
  };
  const run=async(cmd,input)=>{
    const payload=input===undefined?'':" <<'PEOS_DATA'\n"+JSON.stringify(input)+"\nPEOS_DATA";
    let r=await tools.exec_command({cmd:'umask 077; '+cmd+payload,workdir:io,
        yield_time_ms:30000,max_output_tokens:20000}), out=r.output;
    while(r.session_id){
      r=await tools.write_stdin({session_id:r.session_id,chars:'',yield_time_ms:30000,max_output_tokens:20000});
      out+=r.output;
    }
    ok(r.exit_code===0,'checkpoint filesystem operation failed');
    return out;
  };
  const python=async(code,input)=>run("python3 -IB -c '"+code+"'",input);
  const meta=async(waiting=false)=>{
    let match=null,cursor;
    do {
      const raw=await tools.mcp__codex_apps__library_list({surface:'library',library_path:folder,
        include_folders:false,include_generated:true,recursive:false,limit:200,...(cursor?{cursor}:{})});
      const page=body(raw);
      ok(Array.isArray(page.items)&&!page.warnings?.length,'incomplete Library listing');
      page.items.forEach((item,i)=>{
        if(item.name!==name)return;
        ok(!match&&item.path===folder+'/'+name&&str(item.library_file_id)&&str(item.file_id)&&
           num(Number(item.version_id))&&String(Number(item.version_id))===String(item.version_id)&&
           num(item.size_bytes)&&item.size_bytes>0&&!item.site_metadata,'ambiguous Library checkpoint');
        match={item,result:raw.structuredContent??JSON.parse(raw.content[0].text),selection:String(i).padStart(3,'0')};
      });
      cursor=page.next_cursor;
    }while(cursor);
    if(match)ok(pinned===match.item.library_file_id && (waiting||floor<=Number(match.item.version_id)),
                'changed checkpoint identity or stale checkpoint');
    return match;
  };
  const verify=async(path,expected,attrs=[])=>JSON.parse(await python(`
import hashlib,os,json,sys,stat
from pathlib import Path
x=json.load(sys.stdin)
p=Path(x["path"])
assert p.resolve()==p and p.is_relative_to(Path.cwd()) and p.name==x["name"]
s=p.lstat()
assert s.st_nlink==1 and stat.S_ISREG(s.st_mode)
b=p.read_bytes()
h=hashlib.sha256(b).hexdigest()
assert len(b)==x["bytes"] and x.get("sha256",h)==h
attrs={it["name"]:it["value"] for it in x["attrs"]}
if "file_id" in x:
    attrs["user.library-file-id"]=x["file_id"]
    attrs.setdefault("user.library-file-version",str(x["version"]))
    assert str(x["version"])==attrs["user.library-file-version"]
    for a,v in attrs.items():
        assert a.startswith("user.library-")
        if a in os.listxattr(p):
            old=os.getxattr(p,a).decode()
            assert old==v or (a=="user.library-file-version" and x["ack"] and old==str(x["version"]-1))
        if x["ack"]:
            os.setxattr(p,a,v.encode())
        assert os.getxattr(p,a).decode()==v
else:
    assert not any(a.startswith("user.library-") for a in os.listxattr(p))
print(json.dumps(dict(sha256=h,bytes=len(b))))
`,{...expected,path,name,attrs,ack:attrs.length>0}));
  const reply=async v=>python(`
from pathlib import Path
import sys,json,tempfile,os
v=json.load(sys.stdin)
with tempfile.NamedTemporaryFile(dir=".",delete=False,mode="w") as f:
    json.dump(v,f)
    f.flush()
    os.fsync(f.fileno())
try:
    assert not os.path.lexists(v["id"]+".reply")
    os.replace(f.name,v["id"]+".reply")
finally:
    if os.path.exists(f.name): os.unlink(f.name)
`,v);
  const incoming=async()=>JSON.parse(await python(`
from pathlib import Path
import json,re,os
assert Path.cwd().stat().st_mode&511==448
req=[]
for p in Path.cwd().glob("*.req"):
    if p.with_suffix(".reply").exists():continue
    assert re.fullmatch("[0-9a-f]{32}",p.stem) and p.resolve()==p and p.stat().st_nlink==1
    item=json.loads(p.read_bytes())
    assert item["id"]==p.stem
    req.append(item)
assert len(req)<=1
print(json.dumps(req))
`));
  const serve=async q=>{
    ok(q.name===name&&/^[a-f0-9]{32}$/.test(q.id)&&['fetch','create','replace'].includes(q.op),
       'invalid checkpoint request');
    const id=q.id;
    const result={id,ok:true,directory_id:folderId};
    let prior=await meta(),ack;
    if(q.op==='fetch'&&!prior){
      ok(enroll===true&&!pinned,'missing checkpoint');
      await reply({...result,missing:true,enroll:true});
      return;
    }
    if(q.op!=='fetch'){
      const create=q.op==='create';
      ok(q.directory_id===folderId&&num(q.bytes)&&q.bytes>0&&/^[0-9a-f]{64}$/.test(q.sha256)&&
         (create?(enroll===true&&!prior&&!pinned&&q.phase==='READY'):
           (prior&&pinned===q.file_id&&q.version===Number(prior.item.version_id)&&
           ['PENDING','RELEASED','COMMITTED'].includes(q.phase))),'checkpoint conflict');
      const file=io+'/'+id+'.out/'+name;
      const check={bytes:q.bytes,sha256:q.sha256};
      await verify(file,{...check,...(create?{}:{file_id:pinned,version:q.version})});
      const res=create?await tools.mcp__codex_apps__library_create_library_file(
        {file,directory_id:folderId,library_artifact_type:'other'}):
        await tools.mcp__codex_apps__library_replace_library_file(
        {file,library_file_id:pinned,expected_current_version:q.version,
         version_reason:'PEOS FULL '+q.phase});
      const obj=body(res);
      ok(!obj.warnings?.length,'unconfirmed checkpoint upload');
      ack=obj.results?.[0]??obj;
      ok(ack.status==='succeeded'&&ack.file_name===name&&ack.file_size_bytes===q.bytes&&
        str(ack.library_file_id)&&num(ack.current_version_number)&&
        (create?(ack.directory_id===folderId||ack.path===folder+'/'+name):
            (ack.library_file_id===pinned&&ack.current_version_number===q.version+1)),
        'checkpoint ACK mismatch');
      pinned=ack.library_file_id;
      floor=ack.current_version_number;
      await verify(file,{...check,file_id:pinned,version:floor},ack.xattrs?.length?ack.xattrs:
            [{name:'user.library-file-version',value:String(floor)}]);
      report({status:'saved',phase:q.phase,file,ack});
      // List visibility can lag behind a confirmed save. Retry reads only.
      for(let retry=0; retry<6; retry++){
        prior=await meta(true);
        if(prior&&Number(prior.item.version_id)>=floor) break;
        await run("sleep 1");
      }
      ok(prior&&Number(prior.item.version_id)===floor&&prior.item.file_id===ack.file_id,
           'checkpoint provider version unavailable');
    }
    ok(prior&&pinned===prior.item.library_file_id,'unavailable checkpoint');
    const {item,result:res,selection}=prior;
    const version=Number(item.version_id);
    const path=io+'/'+id+'.in'+item.path;
    const pulled=JSON.parse(await run("python3 '"+skill+"/scripts/library_download.py'",
                 {result:res,selection,destination:id+'.in'}));
    ok(!pulled.warnings?.length&&pulled.files?.length===1&&pulled.files[0]===path,'checkpoint transfer failed');
    const proof=await verify(path,{file_id:pinned,version,bytes:item.size_bytes,...(ack?{sha256:q.sha256}:{})});
    await reply({...result,file_id:pinned,version,path,...proof});
    report({status:'verified',phase:q.phase??'fetch',fileId:pinned,version,path,...proof});
    floor=version;
  };
  const service=async()=>{
    const [q]=await incoming();
    if(!q)return false;
    try {await serve(q);}
    catch(e){
      await reply({id:q.id,ok:false}).catch(()=>{});
      throw e;
    }
    return true;
  };
  // During a turn Python may block at a durable barrier before a host frame.
  // Preserve one PTY session, poll that process only, and never resubmit a write.
  const pump=async(r,blocking)=>{
    let output=r.output??'';
    for(let i=0;r.session_id&&(blocking||!output);i++){
      if(!await service()&&!blocking&&i>=1)break;
      ok(i<200,'stalled checkpoint host');
      r=await tools.write_stdin({session_id:r.session_id,chars:'',yield_time_ms:350,max_output_tokens:64000});
      output+=r.output??'';
    }
    return {...r,output};
  };
  const exec_command=async p=>{
    let shell='umask 077; export PEOS_LIBRARY_IO='+io+'; '+p.cmd;
    return pump(await tools.exec_command({...p,cmd:shell,yield_time_ms:Math.min(p.yield_time_ms??500,500)}),!p.tty);
  };
  return {exec_command,write_stdin:async p=>pump(await tools.write_stdin(p),false),
          mcp__codex_apps__library_search:p=>tools.mcp__codex_apps__library_search(p),
          mcp__codex_apps__library_replace_library_file:p=>tools.mcp__codex_apps__library_replace_library_file(p),
          mcp__codex_apps__library_prepare_materialize:p=>tools.mcp__codex_apps__library_prepare_materialize(p),
          service,identity:()=>({fileId:pinned,minimumVersion:floor})};
})
