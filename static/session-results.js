// Completed-turn review is a projection of core unread/runtime state only.
// This is an explicit organizational action, never a task-completion signal.
const _sessionArchivePending=new Set();
function _sessionArchiveKey(session){
  return JSON.stringify([_sessionResultsProfile(session),session.session_id]);
}
async function _archiveSessionResult(session,button){
  const key=_sessionArchiveKey(session);
  if(_sessionArchivePending.has(key)||!_sessionArchiveAllowed(session)) return false;
  _sessionArchivePending.add(key);
  button.disabled=true;button.setAttribute('aria-busy','true');
  try{
    return await _archiveSession(session,!session.archived);
  }finally{
    _sessionArchivePending.delete(key);
    button.disabled=false;button.setAttribute('aria-busy','false');
    _renderSessionEndActions();
  }
}
function _sessionArchiveAllowed(session){
  if(!session||!session.session_id||!_sessionResultsInActiveProfile(session)) return false;
  if(_isReadOnlySession(session)||_isChildSession(session)) return false;
  return !['running','attention'].includes(_sessionInboxState(session).kind);
}
function _sessionHasFinishedAnswer(session,messages){
  const last=Array.isArray(messages)&&messages.at(-1);
  return !!(last&&last.role==='assistant'&&!last.tool_calls?.length&&!last._live&&
    _sessionResultDetails({...session,messages}).kind==='success');
}
function _renderSessionEndActions(){
  const host=document.getElementById('sessionEndActions');
  if(!host) return;
  const session=typeof S!=='undefined'&&S.session;
  const messages=typeof S!=='undefined'&&S.messages;
  const cached=session&&_allSessions.find(row=>row.session_id===session.session_id&&
    _sessionResultsProfile(row)===_sessionResultsProfile(session));
  const visible=!!(_sessionArchiveAllowed(session)&&(!cached||_sessionArchiveAllowed(cached))&&
    !S.busy&&!S.activeStreamId&&
    !(typeof INFLIGHT!=='undefined'&&INFLIGHT[session.session_id])&&
    !(typeof _loadingSessionId!=='undefined'&&_loadingSessionId)&&
    (session.archived?Array.isArray(messages)&&messages.length>0:_sessionHasFinishedAnswer(session,messages)));
  host.hidden=!visible;
  if(!visible) return;
  let button=host.querySelector('button');
  if(!button){button=_sessionResultButton('',()=>{});host.appendChild(button);}
  button.textContent=t(session.archived?'session_end_restore':'session_end_archive');
  button.title=t(session.archived?'session_end_restore_hint':'session_end_archive_hint');
  button.disabled=_sessionArchivePending.has(_sessionArchiveKey(session));
  button.setAttribute('aria-busy',String(button.disabled));
  const final=messages.at(-1),profile=S.activeProfile;
  button.onclick=()=>{
    _renderSessionEndActions();
    if(host.hidden||S.session!==session||S.activeProfile!==profile||S.messages.at(-1)!==final) return false;
    return _archiveSessionResult(session,button);
  };
}

function _sessionResultText(value){
  if(typeof value==='string') return value;
  if(Array.isArray(value)) return value.filter(p=>p&&p.type==='text').map(p=>String(p.text||'')).join('\n');
  return '';
}
function _sessionResultDetails(session){
  const messages=Array.isArray(session.messages)?session.messages:[];
  let lastUser=-1;
  messages.forEach((m,i)=>{if(m.role==='user') lastUser=i;});
  const latest=messages.slice(lastUser+1).filter(m=>m.role==='assistant'&&!m.tool_calls?.length).at(-1);
  const text=latest?_sessionResultText(latest.content):'';
  const runId=latest&&String(latest._anchor_stream_id||latest._stream_id||'');
  const journal=session.runtime_journal;
  const scene=latest&&latest._anchor_activity_scene;
  let terminal=latest&&String(latest._terminal_state||scene?.terminal_state||'');
  if(journal&&runId&&journal.run_id===runId&&journal.terminal_state) terminal=String(journal.terminal_state);
  let kind='review';
  if(latest&&latest._error===true) kind='error';
  else if(['error','failed','auth_required'].includes(terminal)) kind='error';
  else if(['interrupted','cancelled','canceled','tool_limit_reached','stopped'].includes(terminal)) kind='warning';
  else if(terminal==='completed'&&text.trim()&&!latest._partial) kind='success';
  if(session.streaming) kind='running';
  return {kind,text,runId:runId||'',terminal:terminal||''};
}
function _sessionResultsProfile(s){
  return String(s&&s.profile||(typeof S!=='undefined'&&S.activeProfile)||'default');
}
function _sessionResultRevision(s){
  return JSON.stringify([s.session_id,_sessionResultsProfile(s),s.message_count,
    s.transcript_generation,s.last_updated,s.updated_at,s.last_activity_at,
    s.last_assistant_activity_at,s.last_message_at,s.last_stream_id,s._stream_id]);
}
function _sessionResultsInActiveProfile(s){
  const active=String((typeof S!=='undefined'&&S.activeProfile)||'default');
  const profile=_sessionResultsProfile(s);
  return profile===active||(typeof _profileMatchesActiveProfile==='function'&&_profileMatchesActiveProfile(profile,active));
}
function _sessionResultsRows(rows){
  const seen=new Set(),result=[];
  function visit(s){
    if(!s||!s.session_id||seen.has(s.session_id)) return;
    seen.add(s.session_id);
    // Delegated work reports to its parent, not to the user's result inbox.
    if(!_isDelegatedSubagentRow(s)&&_sessionResultsInActiveProfile(s)&&_hasUnreadForSession(s)&&_sessionInboxState(s).kind==='unread') result.push(s);
    for(const child of Array.isArray(s._child_sessions)?s._child_sessions:[]) visit(child);
  }
  for(const s of rows||[]) visit(s);
  return result;
}
function _markSessionResultsRead(snapshots){
  let marked=0;
  for(const snapshot of snapshots||[]){
    const current=_allSessions.find(s=>s.session_id===snapshot.session_id&&_sessionResultsProfile(s)===_sessionResultsProfile(snapshot));
    if(!current||!_sessionResultsInActiveProfile(current)||_sessionResultRevision(current)!==_sessionResultRevision(snapshot)) continue;
    if(_sessionInboxState(current).kind!=='unread'||!_hasUnreadForSession(current)) continue;
    _setSessionViewedCount(snapshot.session_id,Number(snapshot.message_count||0),snapshot.transcript_generation);
    _syncSessionListSnapshotOnVisit(snapshot.session_id,snapshot.message_count,snapshot.last_message_at);
    _clearSessionCompletionUnread(snapshot.session_id,true);
    marked++;
  }
  renderSessionListFromCache();
  return marked;
}

const _sessionResultCache=new Map();
const _sessionResultWaiters=[];
let _sessionResultActiveReads=0;
function _sessionResultAcquire(){
  return new Promise(resolve=>{
    const start=()=>{
      _sessionResultActiveReads++;
      resolve(()=>{_sessionResultActiveReads--;const next=_sessionResultWaiters.shift();if(next) next();});
    };
    if(_sessionResultActiveReads<3) start();else _sessionResultWaiters.push(start);
  });
}
function _sessionResultSnapshotIsCurrent(snapshot){
  const current=_allSessions.find(s=>s.session_id===snapshot.session_id&&_sessionResultsProfile(s)===_sessionResultsProfile(snapshot));
  if(!current||!_sessionResultsInActiveProfile(current)||_sessionResultRevision(current)!==_sessionResultRevision(snapshot)) return false;
  return !['running','attention'].includes(_sessionInboxState(current).kind);
}
function _loadSessionResult(row,force=false){
  const snapshot={...row},key=_sessionResultRevision(snapshot);
  const old=_sessionResultCache.get(key);
  if(old&&(!force||old.pending)) return old.promise;
  const entry={pending:true,value:null,promise:null};
  _sessionResultCache.set(key,entry);
  // Memory only: no transcript content is copied into persistent browser storage.
  if(_sessionResultCache.size>200) _sessionResultCache.delete(_sessionResultCache.keys().next().value);
  entry.promise=(async()=>{
    let release=null;
    try{
      release=await _sessionResultAcquire();
      if(!_sessionResultSnapshotIsCurrent(snapshot)) return {kind:'review',text:'',stale:true};
      const options={timeoutMs:15000,timeoutToast:false,redirect401:false,retries:0};
      const data=await api(`/api/session?session_id=${encodeURIComponent(snapshot.session_id)}&messages=1&resolve_model=0&msg_limit=6`,options);
      if(!data||!data.session) throw new Error('unavailable');
      const session=data.session;
      if(Number.isFinite(session.message_count)&&session.message_count!==snapshot.message_count) return {kind:'review',text:'',stale:true};
      let result=_sessionResultDetails(session);
      if(result.kind==='review'&&result.runId){
        const status=await api(`/api/chat/status?session_id=${encodeURIComponent(snapshot.session_id)}&stream_id=${encodeURIComponent(result.runId)}`,options);
        if(status&&status.runtime_journal) result=_sessionResultDetails({...session,runtime_journal:status.runtime_journal});
      }
      if(!_sessionResultSnapshotIsCurrent(snapshot)) return {kind:'review',text:'',stale:true};
      entry.value=result;
      return result;
    }catch(_){
      entry.value={kind:'review',text:'',loadError:true};
      return entry.value;
    }finally{
      if(release) release();
      entry.pending=false;
      renderSessionListFromCache();
    }
  })();
  return entry.promise;
}

function _sessionResultLabel(kind){
  const symbols={success:'✓',error:'!',warning:'↯',review:'◌',running:'◉'};
  return `${symbols[kind]||'◌'} ${t('session_result_'+kind)}`;
}
function _sessionInboxResultLabel(row,state){
  if(!['idle','unread'].includes(state.kind)) return null;
  const value=_sessionResultCache.get(_sessionResultRevision(row))?.value;
  if(!value||value.stale||value.loadError) return null;
  return {text:_sessionResultLabel(value.kind),kind:value.kind};
}

const _sessionResultsQueue=[];
const _sessionResultsQueued=new Set();
let _sessionResultsLoading=0;
function _primeSessionResults(rows){
  if(typeof api!=='function'||document.visibilityState==='hidden') return;
  // At most 16 recent rows per visible scope, 3 concurrent small tail reads.
  const candidates=[..._sessionResultsRows(rows),...rows.filter(s=>_sessionInboxState(s).kind==='idle')].slice(0,16);
  for(const s of candidates){
    const key=_sessionResultRevision(s);
    if(!_sessionResultsInActiveProfile(s)||_sessionResultCache.has(key)||_sessionResultsQueued.has(key)) continue;
    _sessionResultsQueued.add(key);
    _sessionResultsQueue.push({...s});
  }
  const pump=()=>{
    while(_sessionResultsLoading<3&&_sessionResultsQueue.length){
      const row=_sessionResultsQueue.shift(),key=_sessionResultRevision(row);
      _sessionResultsQueued.delete(key);
      if(!_sessionResultSnapshotIsCurrent(row)||_sessionResultCache.has(key)) continue;
      _sessionResultsLoading++;
      _loadSessionResult(row).finally(()=>{_sessionResultsLoading--;pump();});
    }
  };
  pump();
}

let _sessionResultContext=[];
function _sessionResultButton(label,action){
  const button=document.createElement('button');
  button.type='button';button.className='session-result-button';
  button.textContent=label;button.onclick=action;
  return button;
}
function _renderSessionResultActions(host,rows){
  _renderSessionEndActions();
  _sessionResultContext=_sessionResultsRows(rows).map(s=>({...s}));
  let actions=host.querySelector('.session-result-actions');
  if(!actions){
    actions=document.createElement('div');actions.className='session-result-actions';
    actions.appendChild(_sessionResultButton('',()=>_openSessionResults(_sessionResultContext)));
    actions.appendChild(_sessionResultButton('',()=>{
      const n=_markSessionResultsRead(_sessionResultContext);
      showToast(t('session_results_marked').replace('{count}',n),3000,'info');
    }));
    host.appendChild(actions);
  }
  const count=_sessionResultContext.length;
  const [view,read]=actions.children;
  view.textContent=t('session_results_view')+' · '+count;
  view.disabled=!count;view.title=t('session_results_view_hint');
  read.textContent=t('session_results_read_all');
  read.disabled=!count;read.title=t('session_results_read_hint');
}

function _openSessionResults(rows){
  const previous=document.getElementById('sessionResultsDialog');
  if(previous) previous.close();
  const snapshots=rows.map(s=>({...s}));
  const dialog=document.createElement('dialog');
  dialog.id='sessionResultsDialog';dialog.className='session-results-dialog';
  dialog.setAttribute('aria-labelledby','sessionResultsTitle');
  const header=document.createElement('header');
  const heading=document.createElement('h2');heading.id='sessionResultsTitle';
  heading.textContent=t('session_results_title')+' · '+snapshots.length;
  header.appendChild(heading);
  const close=_sessionResultButton('×',()=>dialog.close());
  close.setAttribute('aria-label',t('dialog_close'));header.appendChild(close);
  const note=document.createElement('p');note.className='session-results-note';
  note.textContent=t('session_results_note');
  const body=document.createElement('div');body.className='session-results-body';
  const footer=document.createElement('footer');
  const shown=new Map();
  const read=_sessionResultButton(t('session_results_mark_shown'),()=>{
    const n=_markSessionResultsRead([...shown.values()]);
    showToast(t('session_results_marked').replace('{count}',n),3000,'info');
    dialog.close();
  });
  read.disabled=true;
  footer.appendChild(read);
  let offset=0;
  const more=_sessionResultButton(t('session_results_more'),()=>appendPage());
  footer.appendChild(more);
  const fill=async(card,snapshot,force=false)=>{
    card.textContent='';
    const title=document.createElement('h3');title.textContent=snapshot.title||t('session_results_untitled');
    const status=document.createElement('p');status.className='session-result-label';
    status.textContent=t('session_results_loading');
    const answer=document.createElement('div');answer.className='session-result-answer';
    const open=_sessionResultButton(t('session_results_open'),()=>{
      if(!_sessionResultsInActiveProfile(snapshot)) return;
      dialog.close();loadSession(snapshot.session_id);
    });
    card.appendChild(title);card.appendChild(status);card.appendChild(answer);card.appendChild(open);
    const result=await _loadSessionResult(snapshot,force);
    if(!dialog.open) return;
    if(!_sessionResultSnapshotIsCurrent(snapshot)||result.stale){
      status.textContent=t('session_results_changed');card.dataset.resultKind='review';
      return;
    }
    if(result.loadError){
      status.textContent=t('session_results_load_error');
      card.appendChild(_sessionResultButton(t('session_results_retry'),()=>fill(card,snapshot,true)));
      return;
    }
    status.textContent=_sessionResultLabel(result.kind);card.dataset.resultKind=result.kind;
    status.title=t('session_results_state_hint');
    // Never interpret transcript text as HTML, JS, or proof of success.
    answer.textContent=result.text||t('session_results_no_answer');
    if(result.text.trim()&&result.kind!=='running') shown.set(_sessionResultRevision(snapshot),snapshot);
    if(result.kind==='success'&&result.text.trim()&&_sessionArchiveAllowed(snapshot)){
      const archive=_sessionResultButton('',async()=>{
        const next=!snapshot.archived;
        if(await _archiveSessionResult(snapshot,archive)) snapshot.archived=next;
        archive.textContent=t(snapshot.archived?'session_end_restore':'session_end_archive');
      });
      archive.textContent=t(snapshot.archived?'session_end_restore':'session_end_archive');
      card.appendChild(archive);
    }
    read.disabled=shown.size===0;
  };
  const appendPage=()=>{
    const page=snapshots.slice(offset,offset+12);offset+=page.length;
    more.disabled=offset>=snapshots.length;more.hidden=more.disabled;
    const cards=page.map(snapshot=>{
      const card=document.createElement('article');card.className='session-result-card';body.appendChild(card);
      return {card,snapshot};
    });
    let cursor=0;
    const worker=async()=>{while(cursor<cards.length&&dialog.open){const item=cards[cursor++];await fill(item.card,item.snapshot);}};
    for(let i=0;i<3;i++) worker();
  };
  dialog.appendChild(header);dialog.appendChild(note);dialog.appendChild(body);dialog.appendChild(footer);
  const lastFocus=document.activeElement;
  dialog.addEventListener('close',()=>{dialog.remove();if(lastFocus?.isConnected) lastFocus.focus();},{once:true});
  dialog.addEventListener('click',event=>{if(event.target===dialog){const box=dialog.getBoundingClientRect();if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom) dialog.close();}});
  document.body.appendChild(dialog);dialog.showModal();appendPage();
}
