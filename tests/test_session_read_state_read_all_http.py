"""«Все прочитано» между устройствами: сервер — единственный источник истины.

Воспроизводит живое расхождение: серверные отметки отстают, а телефон считает
беседы прочитанными по локальной базовой линии. Production JS (sessions.js и
session-results.js) работает в Node против изолированного HTTP-сервера.
"""
import json
import os
from pathlib import Path
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = r'''
const vm=require('vm'), fs=require('fs');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
function client(store){
 const c={console,Map,Set,URL,AbortController,Promise,
  S:{session:null,activeProfile:'default'},
  window:{addEventListener(){}},
  document:{addEventListener(){},getElementById:()=>null,createElement:()=>({style:{},appendChild(){},setAttribute(){},classList:{add(){},remove(){}}}),querySelector:()=>null},
  showToast(){}, t:k=>k,
  localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k),get length(){return store.size},key:i=>[...store.keys()][i]},
  api:async(path,opts={})=>{
   const response=await fetch(input.base+path,{...opts,headers:{'Content-Type':'application/json',...(opts.headers||{})}});
   const data=await response.json();
   if(!response.ok){const e=Error(JSON.stringify(data));e.status=response.status;throw e;}
   return data;
  }
 };
 vm.createContext(c);
 vm.runInContext(fs.readFileSync(input.sessions,'utf8'),c);
 vm.runInContext(fs.readFileSync(input.results,'utf8'),c);
 c.rows=input.rows.map(r=>({...r}));
 vm.runInContext('_allSessions=rows;renderSessionListFromCache=()=>{};_repaintSidebarForBackgroundChurn=()=>{};_isSessionEffectivelyStreaming=s=>false;',c);
 return c;
}
const run=(c,s)=>vm.runInContext(s,c);
const unread=c=>run(c,'_allSessions.filter(_hasUnreadForSession).length');
const sync=async c=>{await run(c,'_syncSharedSessionReadState()');await run(c,'_flushSharedSessionReadState()');};
(async()=>{
 // Телефон: давно прочитал всё локально, миграция уже была, на сервер ничего не ушло.
 const phoneStore=new Map([
  ['hermes-session-viewed-counts',JSON.stringify(Object.fromEntries(input.rows.map(r=>[r.session_id,{message_count:2,transcript_generation:0}])))],
  ['hermes-session-read-state:v1:default',JSON.stringify({pending:{},shared:{},migration_complete:true,migration:{},baselines:{}})],
 ]);
 const desktopStore=new Map();
 const phone=client(phoneStore), desktop=client(desktopStore);
 await sync(desktop); await sync(phone);
 const before={phone:unread(phone),desktop:unread(desktop)};
 // Нажатие настоящей кнопки «Все прочитано» на телефоне (тот же код, что в UI).
 const marked=run(phone,'_markSessionResultsRead(_sessionResultsRows(_allSessions))');
 await run(phone,'_flushSharedSessionReadState()');
 await sync(desktop);
 const afterReadAll={phone:unread(phone),desktop:unread(desktop),marked};
 const reload=client(desktopStore); await sync(reload);
 const saved=await fetch(input.base+'/api/sessions/read-state?profile=default').then(r=>r.json());
 console.log(JSON.stringify({before,afterReadAll,reloaded:unread(reload),
  serverRead:input.rows.every(r=>(saved.read_states[r.session_id]||{}).message_count===2)}));
})().catch(e=>{console.error(e);process.exitCode=1});
'''


def test_read_all_on_phone_converges_with_desktop_when_server_cursors_lag(test_server, cleanup_test_sessions):
    from api import config
    from api.models import Session

    test_root = Path(os.environ["HERMES_WEBUI_TEST_STATE_DIR"]).resolve()
    assert test_root == Path(os.environ["HERMES_HOME"]).resolve()
    assert test_root in Path(config.SESSION_DIR).resolve().parents
    rows = []
    for index in range(12):
        session = Session(
            title=f"Synthetic read-all {index}", profile="default",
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
    # Живое состояние: серверные отметки отстают на одно сообщение.
    request = urllib.request.Request(
        base + "/api/sessions/read-state", method="POST",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"profile": "default", "records": [
            {"session_id": r["session_id"], "message_count": 1,
             "transcript_generation": 0, "last_message_at": 100.0} for r in rows]}).encode())
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200

    run = subprocess.run(
        ["node", "-e", SCRIPT],
        input=json.dumps({"base": base, "rows": rows,
                          "sessions": str(ROOT / "static/sessions.js"),
                          "results": str(ROOT / "static/session-results.js")}),
        text=True, capture_output=True, timeout=90,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    # Оба устройства обязаны видеть одно и то же по серверной истине.
    assert result["before"] == {"phone": 12, "desktop": 12}, result
    # Кнопка на телефоне отмечает всё, и это доходит до компьютера и после перезагрузки.
    assert result["afterReadAll"] == {"phone": 0, "desktop": 0, "marked": 12}, result
    assert result["reloaded"] == 0 and result["serverRead"] is True, result
