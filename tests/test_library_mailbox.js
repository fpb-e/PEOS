// Run with node --test tests/test_library_mailbox.js. All storage is temporary.
// The wrapper, Python Vault, shell helpers, exchange files and xattrs are real.
// Only Library API responses and the download helper are replaced by fixtures.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn, spawnSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const {setTimeout: delay} = require('node:timers/promises');
const toolsDir = path.resolve(__dirname, '../tools');
const source = fs.readFileSync(path.join(toolsDir, 'peos_library_host.js'), 'utf8');
const libraryHost = new Function('return (' + source + ')')();
const folder = '/PEOS/Runtime', folderId = 'fixture-folder', fileId = 'stable-id';
const name = createHash('sha256').update(JSON.stringify(['FULL_RESTART_1', {chat:'sample'}]))
  .digest('hex') + '.checkpoint';
const ticketName = name.replace(/\.checkpoint$/, '.pending');

const runner = `
import sys,json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from peos_restart import Vault
mode = sys.argv[2]
work = Path("work")
for _ in range(int(sys.argv[4])):
    with Vault("cache", {"chat":"sample"}).locked() as preflight:
        assert preflight.require_idle()["phase"] == "READY"
with Vault("cache", {"chat":"sample"}).locked() as v:
    def save(phase):
        v.save(work, ["witness"], phase=phase, event="e", request="r", meta={})
    if mode == "enroll":
        assert v.head is None
        work.mkdir()
        (work/"witness").write_bytes(b"initial")
        save("READY")
    else:
        assert v.restore(work)
        state = work/"witness"
        if mode == "dispatch":
            assert state.read_bytes() == b"initial" and not v.seen("e", "r")
            save("PENDING")
            if sys.argv[3] == "stream":
                print("dispatch", flush=True)
                assert input() == "continue"
            state.write_bytes(b"updated")
            save("RELEASED")
        else:
            assert state.read_bytes() == b"updated" and v.seen("e", "r")
            if mode == "confirm":
                save("COMMITTED")
    print(json.dumps([v.head["phase"], v.head["generation"]]))
`;

const downloader = `
import json,sys,os
from pathlib import Path
request = json.load(sys.stdin)
item = request["result"]["items"][int(request["selection"])]
assert request["selection"] == ("002" if item["name"].endswith(".pending") else "001")
dst = Path.cwd()/request["destination"]/item["path"].lstrip("/")
dst.parent.mkdir(parents=True)
source = "ticket" if item["name"].endswith(".pending") else "provider"
raw = (Path(__file__).parents[2]/source).read_bytes()
if item.get("corrupt"):
    raw = bytes([raw[0]^1]) + raw[1:]
dst.write_bytes(raw)
os.setxattr(dst, "user.library-file-id", item["library_file_id"].encode())
os.setxattr(dst, "user.library-file-version", item["version_id"].encode())
print(json.dumps({"files":[str(dst)]}))
`;

function setup(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mailbox-'));
  const skill = dir + '/fixture', provider = dir + '/provider';
  fs.mkdirSync(skill + '/scripts', {recursive:true});
  fs.writeFileSync(skill + '/scripts/library_download.py', downloader);
  fs.writeFileSync(dir + '/client.py', runner);
  const state = {version:-1, writes:[], verified:[], downloads:0, reuse:[], options:{}, checks:0};
  state.activate = () => {
    fs.writeFileSync(dir+'/ticket', 'fixture');
    state.sideVersion=0;
    state.options.ticket={fileId:'fixture-intent', firstVersion:0, firstObject:'intent-0',
                          baseVersion:state.version};
  };
  const running = new Map();
  t.after(() => {
    for (const {child} of running.values()) if (child.exitCode === null) child.kill();
    fs.rmSync(dir, {recursive:true, force:true});
  });
  const read = async id => {
    const proc = running.get(id);
    assert.ok(proc);
    await Promise.race([proc.done, delay(100)]);
    if (proc.code === undefined) {
      const output = proc.output;
      proc.output = '';
      return {session_id:id, output};
    }
    running.delete(id);
    return {exit_code:proc.code, output:proc.output};
  };
  const upload = (q, phase, side=false) => {
    const filename=side?ticketName:name;
    assert.equal(path.basename(q.file), filename);
    const location = side?dir+'/ticket':provider;
    fs.copyFileSync(q.file, location);
    state.writes.push(phase);
    const v = side?++state.sideVersion:++state.version;
    if (side) {
      state.baseAtReservation=fs.readFileSync(provider);
      state.intent=JSON.parse(fs.readFileSync(location));
    }
    return {structuredContent:{status:'succeeded', directory_id:folderId,
      library_file_id:side?'fixture-intent':fileId,
      current_version_number:v, file_name:filename, file_id:(side?'intent-':'blob-')+v,
      file_size_bytes:fs.statSync(location).size,
      xattrs:[{name:'user.library-file-version', value:String(v)}]}};
  };
  const tools = {
    async exec_command({cmd, workdir}) {
      if (!cmd.includes('client.py')) {
        if (cmd.includes('scripts/library_download.py')) state.downloads++;
        const r = spawnSync('/bin/sh', ['-c', cmd], {cwd:workdir, encoding:'utf8'});
        return {exit_code:r.status, output:r.stdout + r.stderr};
      }
      const child = spawn('/bin/sh', ['-c', cmd], {cwd:workdir});
      const proc = {child, output:''};
      running.set(child.pid, proc);
      for (const stream of [child.stdout, child.stderr]) stream.on('data', d => proc.output += d);
      proc.done = new Promise(resolve => child.once('close', code => {proc.code=code; resolve();}));
      return read(child.pid);
    },
    async write_stdin({session_id, chars}) {
      if (chars) running.get(session_id).child.stdin.write(chars);
      return read(session_id);
    },
    async mcp__codex_apps__library_list(q) {
      assert.equal(q.library_path, folder);
      assert.equal(q.recursive, false);
      if (!q.cursor) return {structuredContent:{items:[], next_cursor:'second'}};
      assert.equal(q.cursor, 'second');
      const items = [{name:'unrelated'}];
      if (state.version >= 0) {
        const item = {name, path:folder+'/'+name, library_file_id:fileId, file_id:'blob-'+state.version,
          version_id:String(state.version), size_bytes:fs.statSync(provider).size,
          corrupt:state.corruptAt === state.version};
        if (state.onCheck) state.onCheck(item, ++state.checks);
        items.push(item);
        if (state.sideVersion!==undefined) items.push({
          name:ticketName,path:folder+'/'+ticketName,library_file_id:'fixture-intent',
          file_id:'intent-'+state.sideVersion,version_id:String(state.sideVersion),
          size_bytes:fs.statSync(dir+'/ticket').size,corrupt:!!state.damageTicket});
        if (state.duplicate) items.push(item);
      }
      return {structuredContent:{items}};
    },
    async mcp__codex_apps__library_create_library_file(q) {
      assert.equal(state.version, -1);
      assert.equal(q.directory_id, folderId);
      return upload(q, 'READY');
    },
    async mcp__codex_apps__library_replace_library_file(q) {
      if (q.library_file_id==='fixture-intent') {
        assert.equal(q.expected_current_version, state.sideVersion);
        assert.equal(q.version_reason, 'PEOS FULL PENDING');
        return upload(q,'ticket',true);
      }
      assert.equal(q.expected_current_version, state.version);
      assert.equal(q.library_file_id, fileId);
      return upload(q, q.version_reason.split(' ').at(-1));
    }
  };
  let calls = 0;
  state.turn = async (mode, identity = state.identity, stream = false, preflights=0) => {
    // Lose every local copy and start a new authenticated host and Python VM.
    const workdir = dir + '/process-' + ++calls, io = dir + '/exchange-' + calls;
    fs.mkdirSync(workdir, {mode:0o700});
    fs.mkdirSync(io, {mode:0o700});
    const host = libraryHost(tools, {io, skill, folder, folderId, name, enroll:mode==='enroll',
      ...identity,...state.options, report:r => {
        if (r.status==='verified') state.verified.push(r.phase);
        if (r.reused) state.reuse.push(r.phase);
        if (state.onReport) state.onReport(r);
      }});
    let r = await host.exec_command({workdir, tty:stream,
      cmd:`exec python3 -IB ../client.py '${toolsDir}' ${mode} ${stream?'stream':'batch'} ${preflights}`});
    if (stream) {
      while (r.session_id && !r.output) r = await host.write_stdin({session_id:r.session_id, chars:''});
      assert.equal(r.output.trim(), 'dispatch');
      assert.equal(state.verified.at(-1), 'PENDING');
      r = await host.write_stdin({session_id:r.session_id, chars:'continue\n'});
      let output = r.output;
      while (r.session_id) {
        r = await host.write_stdin({session_id:r.session_id, chars:''});
        output += r.output;
      }
      r.output = output;
    }
    assert.equal(r.exit_code, 0, r.output);
    state.identity = host.identity();
    assert.deepEqual(state.identity, {fileId, minimumVersion:state.version});
    assert.deepEqual(fs.readdirSync(io).filter(p => p.endsWith('.req')), []);
    return JSON.parse(r.output);
  };
  return state;
}

test('fresh Python processes enroll at version zero, dispatch, confirm, then suppress replay',
     {timeout:30000}, async t => {
  const f = setup(t);
  assert.deepEqual(await f.turn('enroll'), ['READY',1]);
  assert.deepEqual(await f.turn('dispatch', f.identity, true), ['RELEASED',3]);
  assert.deepEqual(await f.turn('confirm'), ['COMMITTED',4]);
  assert.deepEqual(await f.turn('replay'), ['COMMITTED',4]);
  assert.deepEqual(f.writes, ['READY','PENDING','RELEASED','COMMITTED']);
  assert.deepEqual(f.verified, ['READY','fetch','PENDING','RELEASED','fetch','COMMITTED','fetch']);
});

test('normal startup rejects missing, rolled back or ambiguous checkpoints before uploading',
     {timeout:30000}, async t => {
  const f = setup(t);
  await assert.rejects(f.turn('dispatch', {fileId}), /missing checkpoint/);
  assert.deepEqual(f.writes, []);
  await f.turn('enroll');
  await assert.rejects(f.turn('dispatch', {fileId, minimumVersion:1}), /stale checkpoint/);
  f.duplicate = true;
  await assert.rejects(f.turn('dispatch'), /ambiguous Library checkpoint/);
  assert.deepEqual(f.writes, ['READY']);
});

test('damaged readback after a successful write blocks release and leaves PENDING on restart',
     {timeout:30000}, async t => {
  const f = setup(t);
  await f.turn('enroll');
  f.corruptAt = 1;
  await assert.rejects(f.turn('dispatch'), /checkpoint filesystem operation failed/);
  assert.deepEqual(f.verified, ['READY','fetch']);
  f.corruptAt = null;
  await assert.rejects(f.turn('dispatch'), /unresolved write or release/);
  assert.deepEqual(f.writes, ['READY','PENDING']);
});

test('a warm preflight reuses the first download once and only for the old snapshot',
     {timeout:30000}, async t => {
  const f=setup(t);
  await f.turn('enroll');
  f.options.reuseWarm=true;
  const fetched=[];
  f.onReport=r=>{if(r.phase==='fetch') fetched.push(r.path);};
  const start=f.downloads;
  await f.turn('dispatch', f.identity, false, 2);
  assert.deepEqual(f.reuse,['fetch']);
  assert.equal(f.downloads-start,4); // two base reads, intent and release readbacks
  assert.equal(new Set(fetched).size,3);
  const stat=fetched.map(p=>fs.statSync(p));
  assert.equal(new Set(stat.map(s=>s.ino)).size,3);
  assert.ok(stat.every(s=>s.nlink===1));
  assert.deepEqual(f.writes,['READY','PENDING','RELEASED']);
});

test('preflight metadata changes and modified or relinked local copies hold before write',
     {timeout:30000}, async t => {
  const f=setup(t);
  await f.turn('enroll');
  f.options.reuseWarm=true;
  f.onCheck=(item,n)=>{ if(n===2) item.file_id='unexpected-object'; };
  await assert.rejects(f.turn('dispatch', f.identity, false, 1), /changed after preflight/);
  f.onCheck=null;
  for(const damage of [
    p=>fs.writeFileSync(p,Buffer.alloc(fs.statSync(p).size)),
    p=>fs.linkSync(p,p+'.other'),
    p=>assert.equal(spawnSync('python3',['-IB','-c',
      'import os,sys;os.setxattr(sys.argv[1],"user.library-file-version",b"3")',p]).status,0)
  ]){
    let original;
    f.checks=0;
    f.onReport=r=>{if(r.phase==='fetch') original=r.path;};
    // Wait for the second listing, after Python has verified the first fetch.
    f.onCheck=(_,n)=>{if (n===2) damage(original);};
    await assert.rejects(f.turn('dispatch', f.identity, false, 1), /filesystem operation failed/);
  }
  assert.deepEqual(f.writes,['READY']);
});

test('a paired ticket preserves the settled snapshot and is bound through confirmation and replay',
     {timeout:30000}, async t => {
  const f=setup(t);
  await f.turn('enroll');
  f.activate();
  const start=f.downloads;
  await f.turn('dispatch', f.identity, false, 1);
  assert.equal(f.downloads-start,4); // cold: two independent fetches, two write readbacks
  assert.deepEqual(f.reuse,[]);
  assert.equal(f.intent.checkpoint_sha256,createHash('sha256').update(f.baseAtReservation).digest('hex'));
  assert.equal(f.intent.phase,'PENDING');
  assert.equal(f.intent.checkpoint_version,0);
  assert.ok(!('files' in f.intent));
  assert.equal(f.version,1);
  await f.turn('confirm');
  await f.turn('replay');
  assert.deepEqual(f.writes,['READY','ticket','RELEASED','COMMITTED']);
  assert.equal(f.sideVersion,1);
  assert.equal(f.version,2);
  f.sideVersion++;
  await assert.rejects(f.turn('replay'), /unresolved or changed pending ticket/);
  assert.equal(f.writes.length,4);
});

test('a damaged ticket readback leaves the prior snapshot intact and bars replay and downgrade',
     {timeout:30000}, async t => {
  const f=setup(t);
  await f.turn('enroll');
  f.activate();
  f.damageTicket=true;
  await assert.rejects(f.turn('dispatch'), /filesystem operation failed/);
  assert.equal(f.version,0);
  f.damageTicket=false;
  await assert.rejects(f.turn('dispatch'), /unresolved or changed pending ticket/);
  delete f.options.ticket;
  await assert.rejects(f.turn('dispatch'), /pending ticket requires explicit host binding/);
  assert.deepEqual(f.writes,['READY','ticket']);
});

test('a competing ticket change between fetch and reservation stops both uploads',
     {timeout:30000}, async t => {
  const f=setup(t);
  await f.turn('enroll');
  f.activate();
  f.onReport=r=>{if(r.phase==='fetch') f.sideVersion++;};
  await assert.rejects(f.turn('dispatch'), /checkpoint pair changed/);
  assert.deepEqual(f.writes,['READY']);
});
