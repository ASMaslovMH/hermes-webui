'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const DIR = path.join(__dirname, '..', 'static', 'llm-tokens');
const read = name => fs.readFileSync(path.join(DIR, name), 'utf8');
const app = read('app.js');

test('previousWindow отсутствует в app.js', () => {
  assert.equal(app.split('previousWindow').length - 1, 0);
});

test('windowMarkup объявлен с двумя параметрами', () => {
  const decls = [...app.matchAll(/function\s+windowMarkup\s*\(([^()]*)\)/g)];
  assert.equal(decls.length, 1);
  const params = decls[0][1].split(',').map(s => s.trim()).filter(Boolean);
  assert.deepEqual(params, ['window', 'fetchedAt']);
});

test('вызов windowMarkup передаёт ровно два аргумента', () => {
  assert.ok(app.includes('windowMarkup(window, snapshot.fetchedAt)'), 'нет вызова windowMarkup(window, snapshot.fetchedAt)');
  const rest = app.replace(/function\s+windowMarkup\s*\([^()]*\)/g, '');
  const three = rest.match(/windowMarkup\([^()]*,[^()]*,[^()]*\)/g) || [];
  assert.deepEqual(three, []);
});

test('нет дедупа списков моделей через join("\\n")', () => {
  assert.ok(!app.includes(".models.join('\\n')"), 'найден .models.join(\'\\\\n\')');
  assert.ok(!/\.models\.join\(\s*'\\{1,2}n'\s*\)/.test(app), 'найден join по переводу строки');
  assert.ok(app.includes("esc(window.models.join(', '))"), 'пропал вывод esc(window.models.join(\', \'))');
});

test('литерал "Модели:" встречается ровно один раз', () => {
  assert.equal(app.split('Модели:').length - 1, 1);
});
