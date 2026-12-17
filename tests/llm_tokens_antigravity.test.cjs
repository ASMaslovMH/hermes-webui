'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const DIR = path.join(__dirname, '..', 'static', 'llm-tokens');
const CORE = path.join(DIR, 'core.js');
const read = name => fs.readFileSync(path.join(DIR, name), 'utf8');
const AGY = { id: 'antigravity', name: 'Antigravity', connection: 'agy-cli', active: false, models: [] };

function okPayload() {
  return {
    ok: true, provider: 'antigravity', display_name: 'Antigravity', supported: true, status: 'available',
    label: 'Antigravity', quota: null, message: 'Antigravity account limits loaded.',
    account_limits: {
      provider: 'antigravity', source: 'agy_cli_usage', title: 'Antigravity', plan: null, details: [],
      available: true, unavailable_reason: null, fetched_at: '2026-12-02T03:00:00Z',
      windows: [
        { label: 'Gemini · 5 часов', used_percent: 0, remaining_percent: 100, reset_at: '2026-12-02T11:09:27Z', detail: null, limit_window_seconds: 18000 },
        { label: 'Gemini · Неделя', used_percent: 0.11, remaining_percent: 99.89, reset_at: '2026-12-08T17:18:25Z', detail: null, limit_window_seconds: 604800 },
      ],
    },
  };
}

// A. withAntigravity
test('withAntigravity: пустой вход', () => {
  const core = require(CORE);
  assert.equal(typeof core.withAntigravity, 'function');
  assert.deepEqual(core.withAntigravity([]), [AGY]);
});

test('withAntigravity: порядок сохранён, Antigravity последний, не мутирует', () => {
  const core = require(CORE);
  const input = [{ id: 'openai-codex', name: 'Codex' }, { id: 'anthropic', name: 'Claude' }];
  const out = core.withAntigravity(input);
  assert.notEqual(out, input);
  assert.equal(input.length, 2);
  assert.equal(out.length, 3);
  assert.strictEqual(out[0], input[0]);
  assert.strictEqual(out[1], input[1]);
  assert.deepEqual(out[2], AGY);
});

test('withAntigravity: идемпотентность', () => {
  const core = require(CORE);
  const once = core.withAntigravity([{ id: 'anthropic', name: 'Claude' }]);
  const twice = core.withAntigravity(once);
  assert.equal(twice.length, once.length);
  assert.equal(twice.filter(p => p.id === 'antigravity').length, 1);
});

test('withAntigravity: существующий antigravity не заменяется и не дублируется', () => {
  const core = require(CORE);
  const mine = { id: 'antigravity', name: 'Custom' };
  const input = [mine, { id: 'anthropic' }];
  const out = core.withAntigravity(input);
  assert.equal(out.length, 2);
  assert.strictEqual(out[0], mine);
});

test('withAntigravity: невалидный вход даёт один элемент', () => {
  const core = require(CORE);
  for (const bad of [undefined, null, 'x', {}]) {
    const out = core.withAntigravity(bad);
    assert.ok(Array.isArray(out), 'не массив');
    assert.equal(out.length, 1);
    assert.deepEqual(out[0], AGY);
  }
});

// B. normalizeQuota
test('normalizeQuota: antigravity live', () => {
  const core = require(CORE);
  const q = core.normalizeQuota(okPayload());
  assert.equal(q.provider, 'antigravity');
  assert.equal(q.state, 'live');
  assert.equal(q.known, true);
  assert.equal(q.errorKind, null);
  assert.equal(q.retryAt, null);
  assert.equal(q.windows.length, 2);
  const [a, b] = q.windows;
  assert.equal(a.label, 'Gemini · 5 часов');
  assert.equal(a.remaining, 100);
  assert.equal(a.used, 0);
  assert.equal(a.duration, 18000);
  assert.equal(a.resetAt, '2026-12-02T11:09:27Z');
  assert.equal(a.scope, 'account');
  assert.equal(b.label, 'Gemini · Неделя');
  assert.equal(b.remaining, 99.89);
  assert.equal(b.duration, 604800);
  assert.equal(b.resetAt, '2026-12-08T17:18:25Z');
});

test('normalizeQuota: antigravity недоступен', () => {
  const core = require(CORE);
  const q = core.normalizeQuota({
    ok: false, provider: 'antigravity', status: 'unavailable', quota: null,
    account_limits: { available: false, unavailable_reason: 'agy_timeout', windows: [], details: [] },
  });
  assert.equal(q.state, 'error');
  assert.equal(q.known, false);
  assert.deepEqual(q.windows, []);
  assert.equal(q.errorKind, 'unavailable');
});

test('normalizeQuota: нулевой остаток не делает antigravity exhausted', () => {
  const core = require(CORE);
  const p = okPayload();
  p.account_limits.windows[0].remaining_percent = 0;
  p.account_limits.windows[0].used_percent = 100;
  const q = core.normalizeQuota(p);
  assert.equal(q.state, 'live');
  assert.equal(q.known, true);
});

// C. разметка и подключение
test('app.js: вызовы withAntigravity(connectedProviders(', () => {
  const t = read('app.js');
  assert.equal(t.split('withAntigravity(connectedProviders(').length - 1, 2);
});

test('app.js: метки и connection', () => {
  const t = read('app.js');
  for (const x of ["antigravity: 'A'", "'Подписка · Antigravity CLI'", "provider.connection === 'agy-cli'"]) {
    assert.ok(t.includes(x), 'нет: ' + x);
  }
});

test('app.js: withAntigravity импортируется из LlmTokensCore', () => {
  const t = read('app.js');
  const call = t.indexOf('withAntigravity(connectedProviders(');
  const first = t.indexOf('withAntigravity');
  assert.ok(call >= 0, 'нет вызова');
  assert.ok(first >= 0 && first < call, 'нет withAntigravity до первого вызова');
  const m = /const\s*\{([^}]*)\}\s*=\s*window\.LlmTokensCore/.exec(t);
  assert.ok(m, 'нет деструктуризации LlmTokensCore');
  assert.ok(m[1].includes('connectedProviders'), 'нет connectedProviders в деструктуризации');
  assert.ok(m[1].includes('withAntigravity'), 'нет withAntigravity в деструктуризации');
});

test('index.html: версии и порядок скриптов', () => {
  const t = read('index.html');
  for (const x of ['core.js?v=agy-20261211a', 'app.js?v=agy-20261211a', 'stats.js?v=stats-20261125b', 'style.css?v=stats-20261125b']) {
    assert.ok(t.includes(x), 'нет: ' + x);
  }
  for (const x of ['core.js?v=stats-20261125b', 'app.js?v=stats-20261125b']) {
    assert.ok(!t.includes(x), 'устарело: ' + x);
  }
  const c = t.indexOf('core.js?v='), s = t.indexOf('stats.js?v='), a = t.indexOf('app.js?v=');
  assert.ok(c >= 0 && c < s && s < a, 'нарушен порядок core, stats, app');
});

test('app.js: безопасность', () => {
  const t = read('app.js');
  assert.ok(!t.includes('agy -p'), 'найдено: agy -p');
  assert.ok(!t.includes('child_process'), 'найдено: child_process');
});

// D. регрессия
test('connectedProviders не добавляет antigravity сам', () => {
  const core = require(CORE);
  const out = core.connectedProviders({
    providers: [{ id: 'openai-codex', has_key: true, display_name: 'OpenAI Codex', models: ['a'] }],
    active_provider: 'openai-codex',
  });
  assert.equal(out.length, 1);
  assert.equal(out[0].id, 'openai-codex');
});
