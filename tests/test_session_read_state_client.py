"""Execute production sidebar JS in independent browser stores over one fake API.

The boundary emulates only HTTP read-state storage; unread decisions, migration,
refresh lifecycle, queues and merging execute the real sessions.js functions.
"""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
const vm=require('vm'), assert=require('assert');
const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
const clone=x=>JSON.parse(JSON.stringify(x));
const server={states:{}, calls:[], offline:false, readFailure:false, holdPost:null, holdGet:null};
function storage(seed={}) {
  const data=new Map(Object.entries(seed));
  return {get length(){return data.size},key:i=>[...data.keys()][i]??null,
    getItem:k=>data.get(k)??null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k)};
}
function client(rows, store=storage(), profile='default') {
  let timerId=0;const timers=new Map(), events={};
  const c={console,URL,AbortController,Set,Map,localStorage:store,
    S:{activeProfile:profile,session:null,busy:false},INFLIGHT:{},
    window:{addEventListener:(n,f)=>{(events[n]??=[]).push(f)}},
    document:{addEventListener(){},visibilityState:'visible',hasFocus:()=>true},
    setTimeout:(f,ms)=>{timers.set(++timerId,{f,ms});return timerId},clearTimeout:id=>timers.delete(id),
    setInterval:()=>{throw Error('unexpected recurring timer')},clearInterval(){},
    $:id=>id==='sessionSearch'?{value:''}:null,t:k=>k};
  c.api=async (path,opts={})=>{
    if(path.startsWith('/api/sessions/read-state')) {
      const claim=opts.body?JSON.parse(opts.body).profile:new URL(path,'http://test').searchParams.get('profile');
      const p=c.S.activeProfile||'default';
      const method=opts.method||'GET';
      const body=opts.body?JSON.parse(opts.body):null;
      server.calls.push({profile:p,method,body,opts});
      assert.equal(claim,p,'request carries its captured profile owner claim');
      if(server.offline||(method==='GET'&&server.readFailure)) throw Error('offline/404');
      if(method==='GET'&&server.holdGet) return await server.holdGet(p);
      if(method==='POST'&&server.holdPost) await server.holdPost(body,p);
      if(method==='POST'&&server.rejectPost) await server.rejectPost(body,p);
      const states=server.states[p]??={};
      if(body) for(const r of body.records) {
        const old=states[r.session_id];
        if(!old||r.transcript_generation>old.transcript_generation||
          (r.transcript_generation===old.transcript_generation&&r.message_count>old.message_count)||
          (r.transcript_generation===old.transcript_generation&&r.message_count===old.message_count&&r.last_message_at>old.last_message_at))
          states[r.session_id]={message_count:r.message_count,transcript_generation:r.transcript_generation,last_message_at:r.last_message_at};
      }
      return {profile:p,read_states:clone(states)};
    }
    if(path.startsWith('/api/projects')) return {projects:[]};
    if(path.startsWith('/api/sessions')) return {sessions:clone(c.rows),active_profile:c.S.activeProfile};
    throw Error('unexpected API '+path);
  };
  c.rows=clone(rows);vm.createContext(c);vm.runInContext(source,c);
  vm.runInContext(`
    _allSessions=[];
    _reconcileActiveSessionIdleStateFromList=()=>{};
    _pruneLineageReportCacheToVisibleSessions=()=>{};
    startStreamingPoll=stopStreamingPoll=ensureSessionTimeRefreshPoll=ensureActiveSessionExternalRefreshPoll=()=>{};
    ensureSessionEventsSSE=()=>{};
    animateNextSessionListRefresh=()=>{};
    _repaintSidebarForBackgroundChurn=_repaintSidebarKeepingProjectPicker=renderSessionListFromCache=()=>{};
    _isSessionListUserInteracting=()=>false;
    _sessionListQueryString=()=>'';
  `,c);
  return {store,c,events,run:js=>vm.runInContext(js,c),
    refresh:async()=>{await vm.runInContext('_runRenderSessionListRefresh({}, ++_renderSessionListGen)',c);await tick()},
    unread:()=>vm.runInContext('_allSessions.map(s=>_hasUnreadForSession(s))',c),
    timers:async()=>{const batch=[...timers.values()];timers.clear();for(const {f} of batch)await f();await tick()}};
}
async function tick(){for(let i=0;i<20;i++)await Promise.resolve()}
const row=(count=8,time=80,gen=0,profile='default')=>({session_id:'chat',message_count:count,last_message_at:time,transcript_generation:gen,profile});
(async()=>{BODY})().then(()=>console.log('ok')).catch(e=>{console.error(e);process.exitCode=1});
"""


def evaluate(body):
    script = HARNESS.replace('BODY', body)
    result = subprocess.run(['node', '-e', script], input=json.dumps(
        (ROOT / 'static/sessions.js').read_text()), text=True,
        capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'ok'


def test_phone_visit_clears_desktop_unread_across_independent_stores_and_reload():
    evaluate(r"""
const phone=client([row()],storage({'hermes-session-viewed-counts':'{"chat":8}'}));
const desktopStore=storage({'hermes-session-viewed-counts':'{"chat":2}',
  'hermes-session-completion-unread':'{"chat":{"message_count":8,"completed_at":1}}'});
const desktop=client([row()],desktopStore);
await desktop.refresh();assert.equal(desktop.unread()[0],true);
await phone.refresh();phone.run('_acknowledgeSessionVisit("chat",8,80)');await phone.timers();
await desktop.refresh();
assert.equal(desktop.unread()[0],false,'desktop must adopt phone read acknowledgement');
const reloaded=client([row()],desktopStore);await reloaded.refresh();
assert.equal(reloaded.unread()[0],false,'acknowledgement survives reload');
// A stale snapshot/stream transition must not resurrect the acknowledged result.
reloaded.run('_sessionStreamingById.set("chat",true); _sessionListSnapshotById.set("chat",{message_count:2,last_message_at:20})');
await reloaded.refresh();assert.equal(reloaded.unread()[0],false);
reloaded.c.rows=[row(10,100)];await reloaded.refresh();
assert.equal(reloaded.unread()[0],true,'later reply must remain unread');
assert(server.calls.some(c=>c.method==='GET'));
assert(server.calls.some(c=>c.method==='POST'));
""")


def test_migrates_only_preexisting_exact_profile_counts_without_inventing_reads():
    evaluate(r"""
const saved=storage({'hermes-session-viewed-counts':JSON.stringify({chat:2,foreign:8,done:8}),
  'hermes-session-completion-unread':JSON.stringify({done:{message_count:8,completed_at:1}})});
const c=client([row(),{...row(),session_id:'foreign',profile:'other'},
  {...row(),session_id:'done'},{...row(),session_id:'untouched'}],saved);
await c.refresh();await c.run('_flushSharedSessionReadState()');
assert.equal(server.states.default?.chat?.message_count,2,'migrate the stored count, not current eight');
assert.equal(server.states.default.chat.last_message_at,0,'partial reads cannot acknowledge latest completion');
assert.equal(server.states.default.foreign,undefined,'foreign profile state cannot be exported');
assert.equal(server.states.default.untouched,undefined,'initial render baseline is not an acknowledgement');
assert.equal(c.unread()[2],true,'legacy completion unread survives migration');
assert.equal(server.states.default.done.last_message_at,0,'legacy unread is not evidence of a visit');
await c.refresh();await c.timers();
assert.equal(server.states.default.untouched,undefined,'later refresh cannot migrate the synthetic baseline');
""")


def test_offline_first_boot_and_reload_never_migrate_implicit_render_baselines():
    evaluate(r"""
server.offline=true;const store=storage();const c=client([row()],store);
await c.refresh();assert.equal(c.unread()[0],false);
server.offline=false;
const reloaded=client([row()],store);await reloaded.refresh();await reloaded.timers();
assert.equal(server.states.default?.chat,undefined,'offline boot baseline must never become a shared read');
""")


def test_fresh_browser_uses_server_unread_cursor_instead_of_implicit_baseline():
    evaluate(r"""
server.offline=true;const store=storage();const c=client([row()],store);
await c.refresh();c.unread();
server.offline=false;server.states.default={chat:{message_count:2,transcript_generation:0,last_message_at:20}};
const reloaded=client([row()],store);await reloaded.refresh();
assert.equal(reloaded.unread()[0],true,'a synthetic offline baseline must not outrank shared read intent');
assert.equal(server.states.default.chat.message_count,2);
assert.equal(server.calls.filter(x=>x.method==='POST').length,0);
""")


def test_flush_drains_large_outbox_in_bounded_batches():
    evaluate(r"""
const rows=Array.from({length:205},(_,i)=>({...row(),session_id:'s'+i}));
const c=client(rows);await c.refresh();
for(const r of rows)c.run(`_setSessionViewedCount(${JSON.stringify(r.session_id)},8)`);
await c.run('_flushSharedSessionReadState()');
assert.equal(Object.keys(server.states.default||{}).length,205,'an awaited flush drains all batches');
assert(server.calls.filter(x=>x.method==='POST').every(x=>x.body.records.length<=200));
assert.equal(c.run('Object.keys(_sharedSessionReadState().pending).length'),0);
""")


def test_one_rejected_legacy_cursor_does_not_block_other_device_reads():
    evaluate(r"""
const rows=[{...row(),session_id:'obsolete'}, {...row(),session_id:'healthy'}];
const phone=client(rows,storage({'hermes-session-viewed-counts':JSON.stringify({obsolete:99,healthy:8})}));
const desktop=client(rows,storage({'hermes-session-viewed-counts':JSON.stringify({obsolete:2,healthy:2})}));
server.rejectPost=body=>{
  if(body.records.some(r=>r.session_id==='obsolete')) {
    const e=Error('Read cursor is ahead of the current session');e.status=409;throw e;
  }
};
await phone.refresh();await phone.run('_flushSharedSessionReadState()');
await desktop.refresh();await desktop.run('_flushSharedSessionReadState()');
assert.equal(server.states.default?.healthy?.message_count,8,'one rejected legacy cursor must not poison all valid reads');
assert.equal(desktop.unread()[1],false,'the other device must converge despite an unrelated obsolete cursor');
assert.equal(server.states.default?.obsolete,undefined,'rejected acknowledgement must never be promoted to shared read');
assert(phone.run('!!_sharedSessionReadState().pending.obsolete'),'retain rejected intent for later reconciliation');
// No hot retry loop; the next sidebar refresh can retry the still-unconfirmed cursor.
assert(server.calls.filter(x=>x.method==='POST').length<12,'conflict recovery is bounded');
""")
