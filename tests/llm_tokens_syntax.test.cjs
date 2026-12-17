'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const DIR = path.join(__dirname, '..', 'static', 'llm-tokens');
const read = name => fs.readFileSync(path.join(DIR, name), 'utf8');

for (const name of ['core.js', 'app.js', 'stats.js']) {
  test(`синтаксис ${name}`, () => {
    let message = null;
    try {
      new vm.Script(read(name), { filename: name });
    } catch (e) {
      message = String(e && e.message);
    }
    assert.equal(message, null, `${name}: ${message}`);
  });
}
