"""Explicit archive controls: real frontend code, disposable DOM/API state."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def evaluate(body):
    source = (ROOT / 'static/sessions.js').read_text() + '\n' + (ROOT / 'static/session-results.js').read_text()
    harness = r'''
const vm=require('vm'), source=JSON.parse(require('fs').readFileSync(0,'utf8'));
class Element {
 constructor(tag='div'){this.tagName=tag;this.children=[];this.dataset={};this.attributes={};this.hidden=false;this.disabled=false;this.isConnected=true;this.style={};this._text='';}
 set textContent(v){this._text=v;this.children=[];}
 get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
 appendChild(c){this.children.push(c);c.parentElement=this;return c;}
 setAttribute(k,v){this.attributes[k]=String(v);}
 querySelector(s){return this.children.find(c=>s==='.session-result-actions'?c.className==='session-result-actions':c.tagName==='button')||null;}
 replaceChildren(...children){this.children=children;}
 remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(c=>c!==this);this.isConnected=false;}
 addEventListener(){}
 focus(){}
 showModal(){this.open=true;}
 close(){this.open=false;}
}
const nodes={sessionEndActions:new Element(),msgInner:new Element(),msg:{value:'keep draft'}};
const calls=[],toasts=[],store=new Map(); let refreshes=0;
const context={console,Map,Set,URL,AbortController,Promise,Element,
 S:{session:null,messages:[],busy:false,activeProfile:'default'},INFLIGHT:{},
 window:{addEventListener(){}},document:{createElement:tag=>new Element(tag),getElementById:id=>nodes[id]||null,addEventListener(){},body:new Element(),activeElement:null},
 $:id=>nodes[id]||null, t:k=>k,showToast:text=>toasts.push(text),
 localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)},
 api:async(path,options)=>{calls.push({path,options});return {};},
};
vm.createContext(context);vm.runInContext(source,context);
vm.runInContext(`
renderSessionListFromCache=()=>{};renderSessionList=()=>{refreshes++;};
_captureSessionReflowPositions=()=>new Map();_repaintSidebarAfterSessionCompletion=()=>{};
_isSessionEffectivelyStreaming=s=>!!(s&&(s.is_streaming||s.streaming));
_sessionPrefersReducedMotion=()=>true;
const finished={session_id:'done',profile:'default',message_count:2,messages:[
 {role:'user',content:'Please inspect'},
 {role:'assistant',content:'Actual answer',_anchor_stream_id:'r',_anchor_activity_scene:{terminal_state:'completed'}}]};
`,context);
context.nodes=nodes;context.calls=calls;context.toasts=toasts;
Object.defineProperty(context,'refreshes',{get:()=>refreshes,set:v=>{refreshes=v;}});
const result=vm.runInContext('(async()=>{'+BODY+'})()',context);
result.then(value=>console.log(JSON.stringify(value))).catch(e=>{console.error(e);process.exit(1);});
'''.replace('BODY', json.dumps(body))
    run = subprocess.run(['node', '-e', harness], input=json.dumps(source), text=True, capture_output=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_finished_answer_offers_explicit_archive_at_conversation_end():
    actual = evaluate('''
S.session=finished;S.messages=finished.messages;_allSessions=[finished];
if(typeof _renderSessionEndActions!=='function') return {missing:true};
_renderSessionEndActions();
return {hidden:nodes.sessionEndActions.hidden,label:nodes.sessionEndActions.children[0]?.textContent,calls:calls.length};
''')
    assert actual == {'hidden': False, 'label': 'session_end_archive', 'calls': 0}


def test_archive_requires_current_final_and_no_live_attention_or_read_only_owner():
    actual = evaluate('''
const cases=[
 {},{busy:true},{activeStreamId:'r'},{inflight:true},{loading:true},{cached:{is_streaming:true}},
 {cached:{attention:{kind:'approval',count:1}}},{session:{attention:{kind:'clarify',count:1}}},
 {session:{read_only:true}},{session:{parent_session_id:'p',relationship_type:'child_session'}},
 {session:{profile:'other'}},{messages:[]},{messages:[{role:'user',content:'new'}]},
 {messages:[...finished.messages,{role:'tool',content:'tail'}]},
 {messages:[...finished.messages,{role:'assistant',content:'process',_live:true,_terminal_state:'completed'}]},
 {messages:[{role:'assistant',content:'done!'}]},
 {messages:[{role:'assistant',content:' ',_terminal_state:'completed'}]},
 {messages:[{role:'assistant',content:'partial',_partial:true,_terminal_state:'completed'}]},
 {messages:[{role:'assistant',content:'error',_error:true,_terminal_state:'completed'}]},
 {messages:[{role:'assistant',content:'stopped',_terminal_state:'cancelled'}]},
];
const shown=cases.map(c=>{
 S.session={...finished,...c.session};S.messages=c.messages||finished.messages;
 S.busy=!!c.busy;S.activeStreamId=c.activeStreamId||null;
 _allSessions=[{...S.session,...c.cached}];
 INFLIGHT.done=c.inflight?{}:null;_loadingSessionId=c.loading?'next':null;
 _renderSessionEndActions();return !nodes.sessionEndActions.hidden;
});
return {shown,calls:calls.length};
''')
    assert actual == {'shown': [True] + [False] * 19, 'calls': 0}


def test_explicit_archive_restore_is_single_flight_and_preserves_transcript_and_draft():
    actual = evaluate('''
S.session=finished;S.messages=finished.messages;_allSessions=[finished];
let release;api=(path,options)=>{calls.push({path,options});return new Promise(r=>release=r);};
_renderSessionEndActions();const button=nodes.sessionEndActions.children[0];
const first=button.onclick();const duplicate=button.onclick();
const pending={calls:calls.length,disabled:button.disabled,busy:button.attributes['aria-busy']};
if(release) release({});await Promise.all([first,duplicate]);
const archived={value:finished.archived,label:button.textContent};
api=async(path,options)=>{calls.push({path,options});return {};};
await button.onclick();
return {pending,archived,restored:finished.archived,label:button.textContent,
 payloads:calls.map(c=>JSON.parse(c.options.body)),draft:nodes.msg.value,same:S.messages===finished.messages,refreshes};
''')
    assert actual == {
        'pending': {'calls': 1, 'disabled': True, 'busy': 'true'},
        'archived': {'value': True, 'label': 'session_end_restore'},
        'restored': False, 'label': 'session_end_archive',
        'payloads': [{'session_id': 'done', 'archived': True}, {'session_id': 'done', 'archived': False}],
        'draft': 'keep draft', 'same': True, 'refreshes': 2,
    }


def test_archive_failure_keeps_open_answer_and_draft_and_allows_retry():
    actual = evaluate('''
S.session=finished;S.messages=finished.messages;_allSessions=[finished];
api=async()=>{throw Error('offline');};
_renderSessionEndActions();const button=nodes.sessionEndActions.children[0];
const result=await button.onclick();
return {result,archived:!!finished.archived,hidden:nodes.sessionEndActions.hidden,
 disabled:button.disabled,label:button.textContent,draft:nodes.msg.value,
 same:S.session===finished&&S.messages===finished.messages,refreshes,toasts};
''')
    assert actual == {'result': False, 'archived': False, 'hidden': False, 'disabled': False,
                      'label': 'session_end_archive', 'draft': 'keep draft', 'same': True,
                      'refreshes': 0, 'toasts': ['session_archive_failedoffline']}


def test_delayed_archive_never_changes_new_profile_session_with_same_id():
    actual = evaluate('''
S.session=finished;S.messages=finished.messages;_allSessions=[finished];
let release;api=(path,options)=>{calls.push({path,options});return new Promise(r=>release=r);};
_showAllProfiles=true;
_renderSessionEndActions();const pending=nodes.sessionEndActions.children[0].onclick();
S.activeProfile='other';const other={...finished,profile:'other',archived:false};
S.session=other;S.messages=other.messages;_allSessions=[other];
if(release)release({});await pending;
return {original:finished.archived,other:other.archived,current:S.session===other,
 label:nodes.sessionEndActions.children[0].textContent,draft:nodes.msg.value,
 payload:JSON.parse(calls[0].options.body)};
''')
    assert actual == {'original': True, 'other': False, 'current': True,
                      'label': 'session_end_archive', 'draft': 'keep draft',
                      'payload': {'session_id': 'done', 'archived': True, 'all_profiles': True, 'profile': 'default'}}


def test_end_action_wired_to_shell_render_busy_load_and_profile_boundaries():
    html = (ROOT / 'static/index.html').read_text()
    ui = (ROOT / 'static/ui.js').read_text()
    sessions = (ROOT / 'static/sessions.js').read_text()
    results = (ROOT / 'static/session-results.js').read_text()
    assert html.index('id="msgInner"') < html.index('id="sessionEndActions"') < html.index('id="liveRunStatus"')
    for start in ['function renderMessages(options){', 'function updateSendBtn(){']:
        assert '_renderSessionEndActions()' in ui.split(start, 1)[1].split('\n', 3)[1:3][0]
    assert '_renderSessionEndActions()' in sessions.split('_loadingSessionId = sid;', 1)[1].split('\n', 2)[1]
    assert '_renderSessionEndActions()' in sessions.split('// Clear the in-flight session marker now that this load has completed', 1)[1].split('\n\n', 1)[0]
    assert '_renderSessionEndActions()' in sessions.split('S.activeProfile=data.active||name;', 1)[1].split('\n', 2)[1]
    assert '_renderSessionEndActions()' in results.split('function _renderSessionResultActions(host,rows){', 1)[1].split('\n', 2)[1]


def test_archive_controls_and_archive_count_are_translated_in_ru_and_en():
    source = (ROOT / 'static/i18n.js').read_text()
    script = 'const document={documentElement:{}};\n' + source + '''\nconsole.log(JSON.stringify(['en','ru'].map(lang=>{
_locale=LOCALES[lang];return [t('session_end_archive'),t('session_end_restore'),t('session_show_archived',3),t('session_hide_archived')];
})));'''
    run = subprocess.run(['node'], input=script, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [
        ['Archive', 'Restore', 'Show 3 archived', 'Hide archived'],
        ['В архив', 'Восстановить', 'Показать архив: 3', 'Скрыть архив'],
    ]
    sessions = (ROOT / 'static/sessions.js').read_text()
    assert "t('session_show_archived',archivedCount)" in sessions
    assert "t('session_hide_archived')" in sessions


def test_archived_legacy_conversation_can_be_restored_without_success_metadata():
    actual = evaluate('''
S.session={...finished,archived:true};S.messages=[{role:'assistant',content:'Legacy answer'}];
_allSessions=[S.session];_renderSessionEndActions();
return {hidden:nodes.sessionEndActions.hidden,label:nodes.sessionEndActions.children[0]?.textContent};
''')
    assert actual == {'hidden': False, 'label': 'session_end_restore'}


def test_completed_preview_card_archives_without_opening_or_marking_read():
    actual = evaluate('''
_allSessions=[finished];api=async(path,options)=>{calls.push({path,options});return path==='/api/session/archive'?{}:{session:finished};};
_openSessionResults([finished]);for(let i=0;i<20;i++)await Promise.resolve();
const dialog=document.body.children.at(-1),card=dialog.children[2].children[0];
const button=card.children.find(c=>c.textContent==='session_end_archive');
if(!button)return {hasArchive:false};
await button.onclick();
return {hasArchive:true,archived:finished.archived,label:button.textContent,open:dialog.open,
 session:S.session,writes:calls.filter(c=>c.options?.method==='POST').map(c=>({path:c.path,body:JSON.parse(c.options.body)}))};
''')
    assert actual == {'hasArchive': True, 'archived': True, 'label': 'session_end_restore',
                      'open': True, 'session': None,
                      'writes': [{'path': '/api/session/archive', 'body': {'session_id': 'done', 'archived': True}}]}
