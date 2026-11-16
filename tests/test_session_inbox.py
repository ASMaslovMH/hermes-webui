"""Inbox presentation derives only from core attention/stream/unread state."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def evaluate(body):
    source = (ROOT / 'static/sessions.js').read_text()
    harness = """
const vm=require('vm'); const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
const context={console,Set,Map,URL,AbortController,window:{addEventListener(){}},document:{addEventListener(){}},
localStorage:{getItem(){return null;},setItem(){}},t:key=>key};
vm.createContext(context); vm.runInContext(source,context);
vm.runInContext('_isSessionEffectivelyStreaming=s=>!!s.is_streaming; _hasUnreadForSession=s=>!!s.has_unread;',context);
console.log(JSON.stringify(vm.runInContext(BODY,context)));
""".replace('BODY', json.dumps(body))
    result = subprocess.run(['node', '-e', harness], input=json.dumps(source), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def dom_setup():
    return """
class Element {
constructor(tag){this.tagName=tag;this.children=[];this.dataset={};this.attributes={};this.textContent='';}
appendChild(c){this.children.push(c);return c;}
replaceChildren(){this.children=[];}
setAttribute(k,v){this.attributes[k]=v;}
}
document.createElement=tag=>new Element(tag);
_allProjects=[{project_id:'p',name:'Trading <safe>'}];
let repaint=0; renderSessionListFromCache=()=>repaint++;
_retireProjectPickerForExplicitRepaint=()=>{};
"""


def test_child_process_rows_are_hidden_until_explicitly_requested():
    result = evaluate("""(() => {
const parent={session_id:'parent',_child_session_streaming:true};
const child={session_id:'child',parent_session_id:'parent',relationship_type:'child_session',is_streaming:true};
const orphan={session_id:'orphan',_orphan_child_session:true,is_streaming:true};
const rows=[parent,child,orphan];
const before=_sessionInboxView(rows,'all');
_showChildSessions=true;
const after=_sessionInboxView(rows,'all');
return {before:before.rows.map(s=>s.session_id),count:before.counts.all,
 running:before.counts.running,after:after.rows.map(s=>s.session_id)};
})()""")
    assert result == {'before': ['parent'], 'count': 1, 'running': 1,
                      'after': ['parent', 'child', 'orphan']}


def test_active_child_does_not_implicitly_expand_sidebar():
    result = evaluate("""(() => {
const parent={session_id:'parent',_child_sessions:[{session_id:'child'}]};
_syncSidebarExpansionForActiveSession([parent],'child');
return [..._expandedChildSessionKeys];
})()""")
    assert result == []


def test_child_visibility_toggle_is_explicit_reused_and_reversible():
    result = evaluate(dom_setup() + """(() => {
const host=new Element('div'),counts={all:1,running:1};
_renderSessionInboxControls(host,counts);
const button=host.children.find(c=>c.dataset.childSessionsToggle==='true');
const before={label:button.textContent,expanded:_sidebarChildRowsExpanded({session_id:'parent'})};
button.onclick();_renderSessionInboxControls(host,counts);
const shown={label:button.textContent,expanded:_sidebarChildRowsExpanded({session_id:'parent'})};
const reused=button===host.children.find(c=>c.dataset.childSessionsToggle==='true');
_expandedChildSessionKeys.add('parent');button.onclick();
return {before,shown,reused,hidden:!_sidebarChildRowsExpanded({session_id:'parent'}),repaint};
})()""")
    assert result == {'before': {'label': 'session_children_show', 'expanded': False},
                      'shown': {'label': 'session_children_hide', 'expanded': True},
                      'reused': True, 'hidden': True, 'repaint': 2}


def test_inbox_controls_show_counts_and_toggle_without_server_writes():
    result = evaluate(dom_setup() + """
(() => {
const host=new Element('div');
_renderSessionInboxControls(host,{all:5,attention:1,running:2,unread:1,idle:1});
const before=host.children.filter(c=>c.dataset.inboxFilter).map(c=>({key:c.dataset.inboxFilter,count:c.children[1].textContent,pressed:c.attributes['aria-pressed']}));
host.children[2].onclick();
const selected=_sessionInboxFilter;
_renderSessionInboxControls(host,{all:5,attention:1,running:2,unread:1,idle:1});
host.children[2].onclick();
return {before,selected,reset:_sessionInboxFilter,repaint};
})()
""")
    assert [c['key'] for c in result['before']] == ['all','attention','running','unread']
    assert [c['count'] for c in result['before']] == ['5','1','2','1']
    assert result['before'][0]['pressed'] == 'true'
    assert result['selected'] == 'running'
    assert result['reset'] == 'all'
    assert result['repaint'] == 2


def test_attention_uses_short_distinct_labels_in_narrow_sidebar():
    result = evaluate("""[
_sessionInboxState({attention:{kind:'approval',count:1}}).label,
_sessionInboxState({attention:{kind:'clarify',count:1}}).label,
_sessionInboxState({attention:{kind:'attention',count:1}}).label
]""")
    assert result == ['session_inbox_approval','session_inbox_clarify','session_attention_generic']


def test_row_status_is_readable_and_project_is_text_not_html():
    result = evaluate(dom_setup() + """
(() => {
const row=_renderSessionInboxStatus({project_id:'p',has_unread:true});
return {className:row.className,text:row.children.map(c=>c.textContent)};
})()
""")
    assert result['className'] == 'session-inbox-status inbox-unread'
    assert result['text'] == ['session_inbox_unread', 'Trading <safe>']


def test_inbox_state_respects_attention_then_running_then_unread():
    result = evaluate("""[
_sessionInboxState({attention:{kind:'clarify',count:1},is_streaming:true,has_unread:true}).kind,
_sessionInboxState({is_streaming:true,has_unread:true}).kind,
_sessionInboxState({has_unread:true}).kind,
_sessionInboxState({}).kind,
_sessionInboxState({_child_session_attention:{kind:'approval',count:1},_child_session_streaming:true}).kind,
_sessionInboxState({_child_session_streaming:true}).kind,
_sessionInboxState({_child_session_has_unread:true}).kind
]""")
    assert result == ['attention', 'running', 'unread', 'idle', 'attention', 'running', 'unread']


def test_active_pins_surface_in_status_groups_and_idle_pins_stay_pinned():
    result = evaluate("""(() => {
const buckets=_sessionInboxBuckets([
{session_id:'run',pinned:true,is_streaming:true},
{session_id:'pin',pinned:true},
{session_id:'result',has_unread:true},
{session_id:'ask',attention:{kind:'approval',count:1}},
{session_id:'old'}]);
return Object.fromEntries(Object.entries(buckets).map(([k,v])=>[k,v.map(s=>s.session_id)]));
})()""")
    assert result == {'attention': ['ask'], 'running': ['run'], 'unread': ['result'],
                      'pinned': ['pin'], 'idle': ['old']}


def test_renderer_wires_inbox_and_does_not_hide_filtered_empty_state():
    source = (ROOT / 'static/sessions.js').read_text()
    render = source[source.index('function renderSessionListFromCache()'):]
    assert '_sessionInboxView(orderedSessions,_sessionInboxFilter)' in render
    assert '_renderSessionInboxControls(inboxHost,inboxView.counts)' in render
    assert '_sessionInboxBuckets(inboxView.rows)' in render
    assert 'sessionText.appendChild(_renderSessionInboxStatus(s))' in render
    assert "t('session_inbox_empty')" in render
    assert 'session-informative' in render
    css = (ROOT / 'static/style.css').read_text()
    assert '.session-inbox-filter:focus-visible' in css
    assert '-webkit-line-clamp:2' in css


def test_inbox_counts_include_pins_and_filter_is_a_read_only_projection():
    result = evaluate("""(() => {
const rows=[{session_id:'pin',pinned:true,is_streaming:true},
{session_id:'question',attention:{kind:'clarify',count:1}},
{session_id:'result',has_unread:true},{session_id:'history'}];
const before=JSON.stringify(rows);
const view=_sessionInboxView(rows,'running');
return {counts:view.counts,ids:view.rows.map(s=>s.session_id),same:before===JSON.stringify(rows),
empty:_sessionInboxView(rows,'unread').rows.map(s=>s.session_id),
all:_sessionInboxView(rows,'invalid').rows.length};
})()""")
    assert result == {'counts': {'all': 4, 'attention': 1, 'running': 1, 'unread': 1, 'idle': 1},
                      'ids': ['pin'], 'same': True, 'empty': ['result'], 'all': 4}
