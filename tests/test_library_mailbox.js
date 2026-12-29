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

const runner = `
import sys,json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from peos_restart import Vault
mode = sys.argv[2]
work = Path("work")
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
assert request["selection"] == "001"
item = request["result"]["items"][1]
dst = Path.cwd()/request["destination"]/item["path"].lstrip("/")
dst.parent.mkdir(parents=True)
raw = (Path(__file__).parents[2]/"provider").read_bytes()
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
  const state = {version:-1, writes:[], verified:[]};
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
  const upload = (q, phase) => {
    assert.equal(path.basename(q.file), name);
    fs.copyFileSync(q.file, provider);
    state.writes.push(phase);
    const v = ++state.version;
    return {structuredContent:{status:'succeeded', directory_id:folderId, library_file_id:fileId,
      current_version_number:v, file_name:name, file_id:'blob-'+v,
      file_size_bytes:fs.statSync(provider).size,
      xattrs:[{name:'user.library-file-version', value:String(v)}]}};
  };
  const tools = {
    async exec_command({cmd, workdir}) {
      if (!cmd.includes('client.py')) {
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
        items.push(item);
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
      assert.equal(q.expected_current_version, state.version);
      assert.equal(q.library_file_id, fileId);
      return upload(q, q.version_reason.split(' ').at(-1));
    }
  };
  let calls = 0;
  state.turn = async (mode, identity = state.identity, stream = false) => {
    // Lose every local copy and start a new authenticated host and Python VM.
    const workdir = dir + '/process-' + ++calls, io = dir + '/exchange-' + calls;
    fs.mkdirSync(workdir, {mode:0o700});
    fs.mkdirSync(io, {mode:0o700});
    const host = libraryHost(tools, {io, skill, folder, folderId, name, enroll:mode==='enroll',
      ...identity, report:r => {if (r.status==='verified') state.verified.push(r.phase);}});
    let r = await host.exec_command({workdir, tty:stream,
      cmd:`exec python3 -IB ../client.py '${toolsDir}' ${mode} ${stream?'stream':'batch'}`});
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
