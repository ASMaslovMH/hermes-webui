"""One-click completed-turn review uses authoritative state, not assistant prose."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def evaluate(body):
    # Real helpers + isolated host state; no production conversations are read.
    source = (ROOT / 'static/session-results.js').read_text() if (ROOT / 'static/session-results.js').exists() else ''
    sessions = (ROOT / 'static/sessions.js').read_text()
    for name in ('_isChildSession', '_isDelegatedSubagentRow'):
        start = sessions.index('function ' + name + '(')
        source += '\n' + sessions[start:sessions.index('\n}', start) + 2]
    harness = '''const window={}; const S={activeProfile:'default'};
const _allSessions=[]; const marked=[];
const t=k=>k; const _hasUnreadForSession=s=>!!s.unread;
const _sessionInboxState=s=>({kind:s.attention?'attention':s.running?'running':s.unread?'unread':'idle'});
const _setSessionViewedCount=sid=>marked.push(sid);
const _syncSessionListSnapshotOnVisit=()=>{};
const _clearSessionCompletionUnread=()=>{};

const renderSessionListFromCache=()=>{};
'''+source+'\n(async()=>{'+body+'})().catch(e=>{console.error(e);process.exit(1)});'
    run = subprocess.run(['node'], input=harness, text=True, capture_output=True, timeout=20)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_batch_read_excludes_running_attention_and_newer_turns():
    actual = evaluate('''
const rows=[{session_id:'done',unread:true,message_count:2},
 {session_id:'live',unread:true,running:true,message_count:2},
 {session_id:'ask',unread:true,attention:true,message_count:2},
 {session_id:'changed',unread:true,message_count:2},
 {session_id:'read',message_count:2}];
_allSessions.push(...rows);
const snapshots=_sessionResultsRows(rows).map(s=>({...s}));
rows[3].message_count=4;
const result=_markSessionResultsRead(snapshots);
console.log(JSON.stringify({marked,result}));''')
    assert actual == {'marked': ['done'], 'result': 1}


def test_outcome_uses_latest_turn_metadata_never_success_prose():
    actual = evaluate('''
const cases=[
 {messages:[{role:'user',content:'x'},{role:'assistant',content:'Успешно завершено!'}]},
 {messages:[{role:'user',content:'x'},{role:'assistant',content:'result',_anchor_activity_scene:{terminal_state:'completed'}}]},
 {messages:[{role:'assistant',content:'old',_anchor_activity_scene:{terminal_state:'completed'}},{role:'user',content:'new'}]},
 {messages:[{role:'assistant',content:'bad',_error:true}]},
 {messages:[{role:'assistant',content:'partial',_terminal_state:'tool_limit_reached'}]},
 {messages:[{role:'assistant',content:'old',_anchor_stream_id:'old'}],runtime_journal:{run_id:'new',terminal_state:'completed'}},
 {messages:[{role:'assistant',content:'final',_anchor_stream_id:'run'}],runtime_journal:{run_id:'run',terminal_state:'completed'}},
 {messages:[{role:'assistant',content:'partial',_partial:true,_anchor_activity_scene:{terminal_state:'completed'}}]},
];
console.log(JSON.stringify(cases.map(s=>_sessionResultDetails(s).kind)));''')
    assert actual == ['review', 'success', 'review', 'error', 'warning', 'review', 'success', 'review']


def test_loading_results_is_read_only_deduplicated_and_bounded():
    actual = evaluate('''
const row={session_id:'safe',unread:true,message_count:2};_allSessions.push(row);
const calls=[];
globalThis.api=async(path,opts)=>{calls.push({path,opts});return {session:{messages:[
 {role:'assistant',content:'<img src=x onerror=alert(1)>',_anchor_stream_id:'r',_anchor_activity_scene:{terminal_state:'completed'}}]}};};
const [a,b]=await Promise.all([_loadSessionResult(row),_loadSessionResult(row)]);
console.log(JSON.stringify({calls:calls.length,path:calls[0].path,kind:a.kind,text:a.text,marked}));''')
    assert actual == {'calls': 1, 'path': '/api/session?session_id=safe&messages=1&resolve_model=0&msg_limit=6',
                      'kind': 'success', 'text': '<img src=x onerror=alert(1)>', 'marked': []}


def test_actions_reuse_buttons_and_only_count_completed_unread():
    actual = evaluate('''
class El{
 constructor(){this.children=[];this.dataset={};this.textContent='';}
 appendChild(child){this.children.push(child);return child;}
 querySelector(selector){return this.children.find(c=>c.className==='session-result-actions')||null;}
 setAttribute(){}
}
globalThis.document={createElement:()=>new El(),getElementById:()=>null};
const host=new El(),rows=[{session_id:'ok',unread:true},{session_id:'live',unread:true,running:true},{session_id:'ask',unread:true,attention:true}];
_renderSessionResultActions(host,rows);
const first=host.children[0],before=first.children.map(b=>b.textContent);
_renderSessionResultActions(host,rows);
const same=first===host.children[0];
_renderSessionResultActions(host,[]);
console.log(JSON.stringify({before,same,disabled:first.children.map(b=>b.disabled)}));''')
    assert actual == {'before': ['session_results_view · 1', 'session_results_read_all'], 'same': True,
                      'disabled': [True, True]}


def test_batch_acknowledges_real_core_unread_and_preserves_next_answer():
    source = (ROOT / 'static/sessions.js').read_text() + '\n' + (ROOT / 'static/session-results.js').read_text()
    harness = '''const vm=require('vm'),source=JSON.parse(require('fs').readFileSync(0,'utf8'));
const store=new Map();
const context={console,Map,Set,URL,AbortController,S:{session:null,activeProfile:'default'},
 window:{addEventListener(){}},document:{addEventListener(){}},t:k=>k,
 localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v),
 removeItem:k=>store.delete(k),get length(){return store.size;},key:i=>[...store.keys()][i]}};
vm.createContext(context);vm.runInContext(source,context);
console.log(JSON.stringify(vm.runInContext(`
_isSessionEffectivelyStreaming=s=>!!s.is_streaming;
renderSessionListFromCache=()=>{};
_allSessions=[{session_id:'done',message_count:2,transcript_generation:0,last_message_at:10}];
_setSessionViewedCount('done',1,0);
const before=_hasUnreadForSession(_allSessions[0]);
const marked=_markSessionResultsRead(_sessionResultsRows(_allSessions).map(s=>({...s})));
const after=_hasUnreadForSession(_allSessions[0]);
const stored=JSON.parse(localStorage.getItem(SESSION_VIEWED_COUNTS_KEY)).done;
_allSessions[0].message_count=3;
({before,after,marked,stored,nextUnread:_hasUnreadForSession(_allSessions[0])})
`,context)));'''
    run = subprocess.run(['node', '-e', harness], input=json.dumps(source), text=True, capture_output=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {'before': True, 'after': False, 'marked': 1,
                                     'stored': {'message_count': 2, 'transcript_generation': 0}, 'nextUnread': True}


def test_results_exclude_delegated_subagents_but_keep_user_forks():
    source = (ROOT / 'static/sessions.js').read_text() + '\n' + (ROOT / 'static/session-results.js').read_text()
    harness = '''const vm=require('vm'),source=JSON.parse(require('fs').readFileSync(0,'utf8'));
const context={console,Map,Set,URL,AbortController,S:{session:null,activeProfile:'default'},
 window:{addEventListener(){}},document:{addEventListener(){}},t:k=>k,
 localStorage:{getItem:()=>null,setItem(){},removeItem(){}}};
vm.createContext(context);vm.runInContext(source,context);
console.log(JSON.stringify(vm.runInContext(`
_isSessionEffectivelyStreaming=s=>!!s.is_streaming;
renderSessionListFromCache=()=>{};
const child=(id,extra={})=>({session_id:id,parent_session_id:'parent',
 relationship_type:'child_session',message_count:2,...extra});
const subagents=[child('raw',{raw_source:'subagent',read_only:true}),
 child('tag',{source_tag:'subagent'}),child('source',{source:'subagent'}),
 child('normalized',{raw_source:' Subagent '}),
 child('orphan',{raw_source:'subagent',parent_session_id:'missing'})];
const fork=child('fork',{session_source:'fork',raw_source:'webui'});
const parent={session_id:'parent',message_count:2,_child_sessions:[...subagents,fork]};
_allSessions=[parent,...subagents,fork];
_allSessions.forEach(s=>_setSessionViewedCount(s.session_id,0,0));
const nested=_sessionResultsRows([parent]).map(s=>s.session_id);
const flat=_sessionResultsRows(_allSessions).map(s=>s.session_id);
const marked=_markSessionResultsRead(_sessionResultsRows([parent]).map(s=>({...s})));
({nested,flat,marked,subagentUnread:subagents.map(s=>_hasUnreadForSession(s))})
`,context)));'''
    run = subprocess.run(['node', '-e', harness], input=json.dumps(source), text=True, capture_output=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {'nested': ['parent', 'fork'], 'flat': ['parent', 'fork'],
                                     'marked': 2, 'subagentUnread': [True] * 5}


def test_completed_fork_children_use_real_sidebar_shape_and_active_profile():
    actual = evaluate('''
const child={session_id:'child',unread:true,message_count:2};
const foreign={session_id:'foreign',profile:'other',unread:true,message_count:2};
const parent={session_id:'parent',unread:true,running:true,message_count:2,_child_sessions:[child,foreign]};
child._child_sessions=[parent];
_allSessions.push(parent,child,foreign);
const rows=_sessionResultsRows([parent]);
const count=_markSessionResultsRead(rows.map(s=>({...s})));
console.log(JSON.stringify({ids:rows.map(s=>s.session_id),marked,count}));''')
    assert actual == {'ids': ['child'], 'marked': ['child'], 'count': 1}


def test_tail_reads_share_a_three_request_concurrency_limit():
    actual = evaluate('''
let active=0,max=0;
globalThis.api=async()=>{active++;max=Math.max(active,max);await new Promise(r=>setTimeout(r,5));active--;
 return {session:{messages:[{role:'assistant',content:'x',_anchor_activity_scene:{terminal_state:'completed'}}]}};};
for(let i=0;i<12;i++) _allSessions.push({session_id:'r'+i,unread:true,message_count:2});
await Promise.all(_allSessions.map(s=>_loadSessionResult(s)));
console.log(JSON.stringify({max,marked}));''')
    assert actual == {'max': 3, 'marked': []}
