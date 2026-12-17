'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const DIR = path.join(__dirname, '..', 'static', 'llm-tokens');
const CORE = path.join(DIR, 'core.js');
const read = name => fs.readFileSync(path.join(DIR, name), 'utf8');

function payload(provider, models, hasModels = true) {
  const w = { label: 'Gemini · 5 часов', used_percent: 0, remaining_percent: 100, reset_at: '2026-12-02T11:09:27Z', detail: null, limit_window_seconds: 18000 };
  if (hasModels) w.models = models;
  return {
    ok: true, provider, display_name: provider, supported: true, status: 'available',
    label: provider, quota: null, message: 'ok',
    account_limits: {
      provider, source: 'agy_cli_usage', title: provider, plan: null, details: [],
      available: true, unavailable_reason: null, fetched_at: '2026-12-02T03:00:00Z',
      windows: [w],
    },
  };
}

function win(core, provider, models, hasModels = true) {
  const q = core.normalizeQuota(payload(provider, models, hasModels));
  assert.equal(q.windows.length, 1);
  return q.windows[0];
}

const BASE = { label: 'Gemini · 5 часов', remaining: 100, used: 0, scope: 'account', model: null, resetAt: '2026-12-02T11:09:27Z', duration: 18000 };

test('models: antigravity окно сохраняет models', () => {
  const core = require(CORE);
  const w = win(core, 'antigravity', ['Gemini 4 Neon', 'Gemini 4 Carbon']);
  assert.deepEqual(w.models, ['Gemini 4 Neon', 'Gemini 4 Carbon']);
  assert.deepEqual(w, { ...BASE, models: ['Gemini 4 Neon', 'Gemini 4 Carbon'] });
});

test('models: другой provider тоже сохраняет models', () => {
  const core = require(CORE);
  const w = win(core, 'openai-codex', ['A', 'B']);
  assert.deepEqual(w.models, ['A', 'B']);
});

test('models: trim, пустые, дубли, не-строки чистятся с сохранением порядка', () => {
  const core = require(CORE);
  const w = win(core, 'antigravity', ['  Gemini 4 Neon ', '', '   ', 'Gemini 4 Carbon', 'Gemini 4 Neon', 'Gemini 4 Carbon ', null, 5, {}, ['x'], undefined, 'Z']);
  assert.deepEqual(w.models, ['Gemini 4 Neon', 'Gemini 4 Carbon', 'Z']);
});

test('models: дубль после trim схлопывается', () => {
  const core = require(CORE);
  const w = win(core, 'antigravity', ['B', ' B', 'A', 'B ']);
  assert.deepEqual(w.models, ['B', 'A']);
});

for (const [name, val] of [
  ['строка', 'Gemini 4 Neon, Gemini 4 Carbon'],
  ['null', null],
  ['число', 7],
  ['объект', { 0: 'A' }],
  ['пустой массив', []],
  ['только пустые', ['', '  ', '\t']],
  ['только не-строки', [null, 1, {}, undefined]],
]) {
  for (const provider of ['antigravity', 'openai-codex']) {
    test(`models: ${name} -> ключа models нет (${provider})`, () => {
      const core = require(CORE);
      const w = win(core, provider, val);
      assert.ok(!('models' in w), 'ключ models не должен появляться');
      assert.deepEqual(w, BASE);
    });
  }
}

for (const provider of ['antigravity', 'openai-codex']) {
  test(`models: окно без models имеет прежний вид (${provider})`, () => {
    const core = require(CORE);
    const w = win(core, provider, undefined, false);
    assert.ok(!('models' in w));
    assert.deepEqual(w, BASE);
  });
}

test('models: исходный payload не мутируется', () => {
  const core = require(CORE);
  const p = payload('antigravity', [' A ', 'A']);
  core.normalizeQuota(p);
  assert.deepEqual(p.account_limits.windows[0].models, [' A ', 'A']);
});

test('app.js: ровно один литерал "Модели:"', () => {
  const t = read('app.js');
  assert.equal(t.split('Модели:').length - 1, 1);
});

test('app.js: использует window.models', () => {
  assert.ok(read('app.js').includes('window.models'));
});

test('app.js: join models обёрнут в esc(', () => {
  const t = read('app.js');
  assert.ok(t.includes('.join('), 'нет join');
  assert.ok(/esc\([^\n]*window\.models\.join\(/.test(t), 'нет esc( вокруг window.models.join(');
});

test('app.js: строка моделей в div.reset', () => {
  const t = read('app.js');
  assert.ok(/<div class="reset">Модели:/.test(t), 'нет <div class="reset">Модели:');
});

test('core.js: нет литерала "Модели:"', () => {
  assert.ok(!read('core.js').includes('Модели:'));
});

test('index.html: версия ?v= поднята (cache-bust)', () => {
  const t = read('index.html');
  assert.ok(t.includes('core.js?v=agy-20261211a'));
  assert.ok(t.includes('app.js?v=agy-20261211a'));
  assert.ok(!t.includes('agy-20261202a'));
});
