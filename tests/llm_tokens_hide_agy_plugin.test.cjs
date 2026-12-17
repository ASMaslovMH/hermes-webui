'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const DIR = path.join(__dirname, '..', 'static', 'llm-tokens');
const CORE = path.join(DIR, 'core.js');
const read = name => fs.readFileSync(path.join(DIR, name), 'utf8');
const count = (text, sub) => text.split(sub).length - 1;

const PLUGINS = ['antigravity-subscription-directsdk', 'antigravity-subscription-directsdk-experimental'];
const CODEX = { id: 'openai-codex', display_name: 'OpenAI Codex', has_key: true };
const plugin = id => ({ id, display_name: 'Antigravity Subscription DirectSDK', has_key: true, models: ['m'] });
const OPTION_SETS = [{}, { sharedClaudeLogin: true }];

for (const id of PLUGINS) {
  for (const options of OPTION_SETS) {
    test(`connectedProviders скрывает ${id} при ${JSON.stringify(options)}`, () => {
      const core = require(CORE);
      const rows = core.connectedProviders({ providers: [plugin(id), CODEX] }, {}, options);
      assert.ok(!rows.some(r => r.id === id), 'плагин не должен попадать в список');
      assert.ok(!rows.some(r => /^antigravity-subscription/.test(r.id)));
      assert.equal(rows.filter(r => r.id === 'openai-codex').length, 1);
      assert.equal(rows.length, 1);
    });
  }
}

test('active_provider = плагин: строки плагина нет, остальные неактивны, без исключений', () => {
  const core = require(CORE);
  for (const id of PLUGINS) {
    for (const options of OPTION_SETS) {
      let rows;
      assert.doesNotThrow(() => {
        rows = core.connectedProviders({ active_provider: id, providers: [plugin(id), CODEX] }, {}, options);
      });
      assert.ok(!rows.some(r => r.id === id));
      assert.ok(rows.length >= 1);
      for (const row of rows) assert.equal(row.active, false);
    }
  }
});

test('connectedProviders + withAntigravity: ровно одна карточка antigravity', () => {
  const core = require(CORE);
  for (const options of OPTION_SETS) {
    const rows = core.connectedProviders({ providers: PLUGINS.map(plugin).concat([CODEX]) }, {}, options);
    const list = core.withAntigravity(rows);
    assert.equal(list.filter(r => r.id === 'antigravity').length, 1);
    assert.equal(list.filter(r => String(r.id).startsWith('antigravity-subscription')).length, 0);
    assert.equal(list.filter(r => r.id === 'openai-codex').length, 1);
  }
});

test('регрессия: sharedClaudeLogin сливает claude-subscription-directsdk-experimental в anthropic', () => {
  const core = require(CORE);
  const rows = core.connectedProviders(
    { providers: [{ id: 'claude-subscription-directsdk-experimental', has_key: true, display_name: 'Claude' }] },
    {}, { sharedClaudeLogin: true });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].id, 'anthropic');
  assert.equal(rows[0].connection, 'claude-code');
});

test('регрессия: google -> gemini', () => {
  const core = require(CORE);
  const rows = core.connectedProviders({ providers: [{ id: 'google', has_key: true }] });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].id, 'gemini');
  assert.equal(rows[0].name, 'Gemini');
});

test('регрессия: обычный id antigravity не отфильтровывается', () => {
  const core = require(CORE);
  const rows = core.connectedProviders({ providers: [{ id: 'antigravity', display_name: 'Antigravity', has_key: true }] });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].id, 'antigravity');
  assert.equal(rows[0].name, 'Antigravity');
});

test('регрессия: провайдер без has_key пропускается', () => {
  const core = require(CORE);
  const rows = core.connectedProviders({ providers: [{ id: 'openai-codex', display_name: 'OpenAI Codex' }, { id: 'openai-codex2', has_key: false }] });
  assert.deepEqual(rows, []);
});

test('регрессия: активность, модели и сортировка сохраняются', () => {
  const core = require(CORE);
  const rows = core.connectedProviders({
    active_provider: 'b',
    providers: [
      { id: 'a', has_key: true, models: ['x', { id: 'y' }, 'x'] },
      { id: 'b', has_key: true, models: [] },
    ],
  });
  assert.deepEqual(rows.map(r => r.id), ['b', 'a']);
  assert.equal(rows[0].active, true);
  assert.deepEqual(rows[1].models, ['x', 'y']);
});

test('фильтр живёт в core.js, а не в app.js', () => {
  const coreText = fs.readFileSync(CORE, 'utf8');
  assert.ok(count(coreText, 'antigravity-subscription') >= 1);
  assert.ok(count(coreText, '/^antigravity-subscription') <= 1, 'не более одного определения regex-фильтра');
  assert.equal(count(read('app.js'), 'antigravity-subscription'), 0);
});
