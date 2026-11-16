"""Unsaved-preview confirmation: explicit labels and safe dismissal."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run(action, locale="ru", copy=False):
    script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const action = ACTION;
const listeners = {};
const elements = {};
function element(id) {
  return elements[id] ||= {
    id, style: {display: ''}, textContent: '', value: '', disabled: false,
    classList: {toggle(){},remove(){}}, setAttribute(){},
    addEventListener(name, fn){this[name] = fn;},
    focus(){document.activeElement = this;}
  };
}
global.document = {
  activeElement: null, documentElement: {},
  getElementById: element,
  querySelector(){return null;},
  addEventListener(name, fn){listeners[name] = fn;}
};
global.window = global;
global.localStorage = {setItem(){}};
global.$ = element;
vm.runInThisContext(fs.readFileSync('static/i18n.js', 'utf8'));
const ui = fs.readFileSync('static/ui.js', 'utf8');
vm.runInThisContext(ui.slice(ui.indexOf('const APP_DIALOG='), ui.indexOf('function showPromptDialog(')));
vm.runInThisContext(fs.readFileSync('static/workspace.js', 'utf8'));
setLocale(LOCALE);
vm.runInThisContext(`
S={session:{session_id:'fixture',workspace:'/fixture'},_dirCache:{},_expandedDirs:new Set()};
_previewDirty=true;
api=async()=>({entries:[]});
_restoreExpandedDirs=()=>{};
renderBreadcrumb=()=>{};
renderFileTree=()=>{};
renderSessionArtifacts=()=>{};
clearPreview=()=>{global.clearCalls++;_previewDirty=false;};
`);
global.clearCalls = 0;
(async()=>{
  element('trigger').focus();
  await loadDir('fixture');
  await new Promise(resolve=>setTimeout(resolve,5));
  if(COPY) {
    const expected = LOCALE==='ru'
      ? ['Выйти без сохранения?', 'Несохранённые изменения будут потеряны.', 'Остаться', 'Выйти без сохранения']
      : ['Leave without saving?', 'Unsaved changes will be lost.', 'Stay', 'Leave without saving'];
    assert.deepEqual(['appDialogTitle','appDialogDesc','appDialogCancel','appDialogConfirm'].map(id=>element(id).textContent),expected);
  }
  assert.equal(document.activeElement.id,'appDialogCancel');
  if(action==='escape') listeners.keydown({key:'Escape',preventDefault(){}});
  else if(action==='enter') listeners.keydown({key:'Enter',target:document.activeElement,preventDefault(){}});
  else if(action==='backdrop') element('appDialogOverlay').click({target:element('appDialogOverlay')});
  else element(action==='confirm'?'appDialogConfirm':action==='close'?'appDialogClose':'appDialogCancel').click();
  await Promise.resolve();
  assert.equal(clearCalls,action==='confirm'?1:0);
  assert.equal(vm.runInThisContext('_previewDirty'),action!=='confirm');
  assert.equal(element('appDialogOverlay').style.display,'none');
  await new Promise(resolve=>setTimeout(resolve,5));
  assert.equal(document.activeElement.id,'trigger');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    script = script.replace("ACTION", json.dumps(action)).replace("LOCALE", json.dumps(locale)).replace("COPY", json.dumps(copy))
    result = subprocess.run(["node", "-e", script], cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("locale", ["ru", "en"])
def test_unsaved_dialog_explains_both_actions(locale):
    _run("cancel", locale=locale, copy=True)


@pytest.mark.parametrize("action", ["cancel", "close", "escape", "enter", "backdrop", "confirm"])
def test_only_explicit_confirmation_discards_preview(action):
    _run(action)
