/* Cosmetic instance policy: no API calls, credentials, session or prompt changes. */
(() => {
  'use strict';
  if(window.AgentSmithAppearance) return;
  const script=document.currentScript;
  const assetBase=new URL('.',script&&script.src?script.src:document.baseURI);
  const root=document.documentElement;
  const policy=Object.freeze({enabled:true,skin:'agent-smith',theme:'dark',name:'Agent Smith'});
  window.AgentSmithAppearance=policy;
  root.dataset.agentSmith='on';
  root.dataset.skin=policy.skin;
  root.classList.add('dark');
  try {
    const backupKey='hermes-agent-smith-previous-appearance';
    if(localStorage.getItem(backupKey)===null){
      localStorage.setItem(backupKey,JSON.stringify({theme:localStorage.getItem('hermes-theme'),skin:localStorage.getItem('hermes-skin')}));
    }
    localStorage.setItem('hermes-theme',policy.theme);
    localStorage.setItem('hermes-skin',policy.skin);
  } catch (_) { /* Server-delivered palette still works with storage disabled. */ }

  function applyBrand(){
    document.querySelectorAll('meta[name="theme-color"]').forEach(meta=>{
      meta.setAttribute('content','#0b120e');meta.removeAttribute('media');
    });
    document.querySelectorAll('link[rel="icon"],link[rel="shortcut icon"]').forEach(link=>{
      link.href=new URL('favicon.svg?v=personal-1',assetBase).href;link.type='image/svg+xml';
    });
    if(!document.querySelector('link[rel="icon"]')){
      const link=document.createElement('link');link.rel='icon';link.type='image/svg+xml';
      link.href=new URL('favicon.svg?v=personal-1',assetBase).href;document.head.appendChild(link);
    }
    document.querySelectorAll('meta[name="apple-mobile-web-app-title"]').forEach(meta=>meta.setAttribute('content',policy.name));
    document.querySelectorAll('#appTitlebarTitle,.share-brand-title,body:has(#login-form) h1').forEach(el=>el.textContent=policy.name);
    document.querySelectorAll('.eyebrow').forEach(el=>{
      const first=el.firstChild;
      if(first&&first.nodeType===3) first.textContent=first.textContent.replace(/HERMES/i,'AGENT SMITH');
    });
    if(document.title==='Hermes'||document.querySelector('#login-form')) document.title=policy.name;
    else if(document.title.includes('Hermes')) document.title=document.title.replace('Hermes',policy.name);
    if(typeof window.registerHermesSkin==='function'){
      const computed=getComputedStyle(root),tokens={};
      for(const key of ['--bg','--surface','--surface2','--text','--text2','--muted','--accent','--accent2','--accent3','--accent-contrast','--accent-hover','--accent-text','--accent-bg','--accent-bg-strong','--accent-rgb','--border','--border2','--hover-bg','--code-bg','--code-text','--sidebar','--sidebar-text','--user-bubble','--assistant-bubble','--success','--warning','--danger','--info','--link']) tokens[key]=computed.getPropertyValue(key).trim();
      window.registerHermesSkin({name:policy.name,value:policy.skin,label:policy.name,scheme:'dark',colors:['#090e0c','#70e69a','#e7eee9'],tokens});
    }
    const grid=document.getElementById('skinPickerGrid');
    if(grid&&!document.getElementById('agentSmithScope')){
      const note=document.createElement('p');note.id='agentSmithScope';note.className='agent-smith-scope';
      note.textContent='Agent Smith · единое оформление этой установки на всех устройствах.';
      grid.insertAdjacentElement('afterend',note);
    }
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',applyBrand,{once:true});
  else applyBrand();
  window.addEventListener('load',applyBrand,{once:true});
})();
