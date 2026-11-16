"""Cross-device cursors: production JS clients against the isolated HTTP server.

Only session data and browser host APIs are fixtures; read persistence, profile
routing, HTTP handlers and the unread calculations are production code.
"""
import json
import os
from pathlib import Path
import subprocess
import urllib.request
import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("poison", [False, True], ids=["ordinary", "obsolete-outbox"])
def test_phone_read_converges_desktop_and_reload_over_real_http(test_server, cleanup_test_sessions, poison):
    from api import config
    from api.models import Session

    # conftest must have selected a disposable state tree before any write.
    test_root = Path(os.environ["HERMES_WEBUI_TEST_STATE_DIR"]).resolve()
    assert test_root == Path(os.environ["HERMES_HOME"]).resolve()
    assert test_root in Path(config.SESSION_DIR).resolve().parents
    rows = []
    for index in range(15):
        session = Session(
            title=f"Synthetic shared-read HTTP {index}", profile="default",
            workspace=str(test_root / "test-workspace"), model="synthetic-model",
            messages=[
                {"role": "user", "content": "Synthetic question", "timestamp": 100.0},
                {"role": "assistant", "content": "Synthetic answer", "timestamp": 200.0},
            ],
        )
        session.save()
        cleanup_test_sessions.append(session.session_id)
        rows.append({"session_id": session.session_id, "profile": "default",
                     "message_count": 2, "transcript_generation": 0,
                     "last_message_at": 200.0})
    base = f"http://127.0.0.1:{os.environ['HERMES_WEBUI_TEST_PORT']}"
    # Exercise the real endpoint, not an invented API response.
    try:
        with urllib.request.urlopen(base + "/api/sessions/read-state?profile=default", timeout=20) as response:
            initial = json.load(response)
    except urllib.error.HTTPError as exc:
        initial = {"http_status": exc.code}
    assert "read_states" in initial, initial

    script = r'''
const vm=require('vm'), fs=require('fs');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const source=fs.readFileSync(input.source,'utf8');
function client(store,seen){
 if(input.poison&&seen===2&&!store.has('hermes-session-read-state:v1:default')) {
  store.set('hermes-session-read-state:v1:default',JSON.stringify({pending:{poisonunknown:{message_count:99,transcript_generation:0,last_message_at:0}}}));
 }
 if(!store.has('hermes-session-viewed-counts')){
  store.set('hermes-session-viewed-counts',JSON.stringify(Object.fromEntries(input.rows.map(r=>[r.session_id,{message_count:seen,transcript_generation:0}]))));
  if(seen===1)store.set('hermes-session-completion-unread',JSON.stringify(Object.fromEntries(input.rows.map(r=>[r.session_id,{message_count:2,completed_at:Date.now()}]))));
 }
 const c={console,Map,Set,URL,AbortController,Promise,
  S:{session:null,activeProfile:'default'},
  window:{addEventListener(){}}, document:{addEventListener(){}},
  localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k),get length(){return store.size},key:i=>[...store.keys()][i]},
  api:async(path,opts={})=>{
   const response=await fetch(input.base+path,{...opts,headers:{'Content-Type':'application/json',...(opts.headers||{})}});
   const data=await response.json();
   if(!response.ok){const e=Error(JSON.stringify(data));e.status=response.status;throw e;}
   return data;
  }
 };
 vm.createContext(c);vm.runInContext(source,c);
 c.rows=input.rows.map(r=>({...r}));
 vm.runInContext('_allSessions=rows;renderSessionListFromCache=()=>{};_repaintSidebarForBackgroundChurn=()=>{};_isSessionEffectivelyStreaming=s=>false;',c);
 return c;
}
const evaluate=(c,s)=>vm.runInContext(s,c);
const count=c=>evaluate(c,'_allSessions.filter(_hasUnreadForSession).length');
(async()=>{
 const phone=client(new Map(),2), desktopStore=new Map(), desktop=client(desktopStore,1);
 if(evaluate(phone,'typeof _syncSharedSessionReadState')!=='function'){
  console.log(JSON.stringify({missing:'shared read sync'}));return;
 }
 const before=count(desktop);
 await evaluate(phone,'_syncSharedSessionReadState()');
 await evaluate(phone,'_flushSharedSessionReadState()');
 await evaluate(desktop,'_syncSharedSessionReadState()');
 const after=count(desktop);
 const stale=await fetch(input.base+'/api/sessions/read-state',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile:'default',records:input.rows.map(r=>({...r,message_count:1,last_message_at:0}))})});
 if(!stale.ok)throw Error('stale acknowledgement response '+stale.status);
 const reloaded=client(desktopStore,1);
 await evaluate(reloaded,'_syncSharedSessionReadState()');
 const saved=await fetch(input.base+'/api/sessions/read-state?profile=default').then(r=>r.json());
 console.log(JSON.stringify({before,after,reloaded:count(reloaded),serverRead:input.rows.every(r=>saved.read_states[r.session_id]?.message_count===2)}));
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    run = subprocess.run(
        ["node" , "-e", script],
        input=json.dumps({"base": base, "rows": rows, "source": str(ROOT / "static/sessions.js"), "poison": poison}),
        text=True, capture_output=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"before": 15, "after": 0, "reloaded": 0, "serverRead": True}
