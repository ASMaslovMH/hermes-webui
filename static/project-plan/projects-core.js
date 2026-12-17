(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ProjectsCore = api;
}(globalThis, function () {
  'use strict';
  /* Pure logic for the projects catalog page: no DOM, no network, no clock.
   * validateRegistry throws Error('Некорректный реестр: <field>: ...') in a fixed field order.
   * Snapshot: {updated_at, units:{name:{load,active,sub,enabled}}, cron:{id:{status,delivery_error,enabled}}}.
   * deriveStatus -> {state: ok|idle|problem|unknown, reasons}; problems are listed before idle reasons.
   * filterItems opts: {query, access, state, flag}; groupItems keeps registry group order. */
  const ACCESS = Object.freeze({
    public: 'Публично', pin: 'PIN', 'cf-access': 'Cloudflare Access', login: 'Логин',
    telegram: 'Telegram', tunnel: 'Временный туннель', me: 'Только я',
  });
  const FLAGS = Object.freeze({duplicate: 'Дубль', candidate: 'Кандидат в архив'});
  const PREFIX = 'Некорректный реестр: ';

  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const nonEmpty = v => typeof v === 'string' && v.length > 0;
  const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
  function fail(field, detail) { throw new Error(PREFIX + field + (detail ? ': ' + detail : '')); }

  function validUrl(u) {
    if (u === null) return true;
    if (typeof u !== 'string' || !u.startsWith('https://')) return false;
    try { new URL(u); return true; } catch (e) { return false; }
  }
  function validPath(p) {
    if (p === null) return true;
    if (!nonEmpty(p) || p.startsWith('/')) return false;
    return !p.split('/').includes('..');
  }

  function validateRegistry(reg) {
    if (!isObj(reg)) fail('schema_version', 'реестр не объект');
    if (reg.schema_version !== 1) fail('schema_version', 'ожидается 1');
    if (!nonEmpty(reg.updated_at) || !Number.isFinite(Date.parse(reg.updated_at))) fail('updated_at', 'нужна дата');
    if (!Array.isArray(reg.groups) || reg.groups.length === 0) fail('groups', 'нужен непустой массив');
    const groupIds = new Set();
    for (const g of reg.groups) {
      if (!isObj(g) || !nonEmpty(g.id) || !nonEmpty(g.title) || !nonEmpty(g.blurb)) fail('group', 'нужны id, title, blurb');
      if (groupIds.has(g.id)) fail('group', 'повтор id ' + g.id);
      groupIds.add(g.id);
    }
    if (!Array.isArray(reg.items) || reg.items.length === 0) fail('items', 'нужен непустой массив');
    const itemIds = new Set();
    for (const it of reg.items) {
      if (!isObj(it)) fail('item.id', 'элемент не объект');
      if (!nonEmpty(it.id) || itemIds.has(it.id)) fail('item.id', 'пустой или повторный id');
      itemIds.add(it.id);
      const at = it.id;
      if (!nonEmpty(it.group) || !groupIds.has(it.group)) fail('item.group', at);
      if (!nonEmpty(it.title)) fail('item.title', at);
      if (!nonEmpty(it.summary)) fail('item.summary', at);
      if (!Array.isArray(it.kind) || it.kind.length === 0 || !it.kind.every(nonEmpty)) fail('item.kind', at);
      if (typeof it.access !== 'string' || !has(ACCESS, it.access)) fail('item.access', at);
      if (!validUrl(it.url)) fail('item.url', at);
      if (!Array.isArray(it.units) || !it.units.every(u => typeof u === 'string' && (u.endsWith('.service') || u.endsWith('.timer')))) fail('item.units', at);
      if (!Array.isArray(it.cron) || !it.cron.every(nonEmpty)) fail('item.cron', at);
      if (!validPath(it.path)) fail('item.path', at);
      if (it.stage !== undefined && it.stage !== null && !nonEmpty(it.stage)) fail('item.stage', at);
      if (it.note !== undefined && !nonEmpty(it.note)) fail('item.note', at);
      if (it.flag !== undefined && (typeof it.flag !== 'string' || !has(FLAGS, it.flag))) fail('item.flag', at);
    }
    return reg;
  }

  function deriveStatus(item, snapshot) {
    if (snapshot === null || snapshot === undefined) return {state: 'unknown', reasons: ['нет снимка статуса']};
    const units = item.units || [], crons = item.cron || [];
    if (units.length === 0 && crons.length === 0) return {state: 'idle', reasons: ['нет процесса — файлы или проект']};
    const su = snapshot.units || {}, sc = snapshot.cron || {};
    const problems = [], idle = [];
    let live = false;
    for (const u of units) {
      const e = su[u];
      if (!e || e.load === 'not-found') { problems.push('нет юнита: ' + u); continue; }
      if (e.active === 'failed') { problems.push('упал: ' + u); continue; }
      if (u.endsWith('.timer')) {
        const svc = u.slice(0, -'.timer'.length) + '.service';
        const s = su[svc];
        if (s && s.active === 'failed') { problems.push('упал: ' + svc); continue; }
      }
      if (e.active === 'active') live = true;
      else idle.push((e.enabled === 'disabled' ? 'выключен: ' : 'не запущен: ') + u);
    }
    for (const c of crons) {
      const j = sc[c];
      if (!j) { problems.push('нет cron: ' + c); continue; }
      if (j.enabled === false) { idle.push('cron выключен: ' + c); continue; }
      if (j.status === 'ok') {
        if (j.delivery_error) problems.push('cron ' + c + ': доставка — ' + j.delivery_error);
        else live = true;
      } else if (j.status) {
        problems.push('cron ' + c + ': ' + j.status + (j.delivery_error ? ' — ' + j.delivery_error : ''));
      }
    }
    const state = problems.length ? 'problem' : (live ? 'ok' : 'idle');
    return {state, reasons: problems.concat(idle)};
  }

  function summarize(items, snapshot) {
    const r = {total: items.length, ok: 0, idle: 0, problem: 0, unknown: 0};
    for (const it of items) r[deriveStatus(it, snapshot).state] += 1;
    return r;
  }

  function attention(items, snapshot) {
    const out = [];
    for (const it of items) {
      const s = deriveStatus(it, snapshot);
      if (s.state === 'problem') out.push({id: it.id, title: it.title, reasons: s.reasons});
    }
    return out;
  }

  function filterItems(items, snapshot, opts) {
    const o = opts || {};
    const terms = String(o.query || '').toLowerCase().split(/\s+/).filter(Boolean);
    const access = o.access === undefined ? 'all' : o.access;
    const state = o.state === undefined ? 'all' : o.state;
    const flag = o.flag === undefined ? 'all' : o.flag;
    return items.filter(it => {
      if (access !== 'all' && it.access !== access) return false;
      if (flag === 'any') { if (!it.flag) return false; }
      else if (flag !== 'all' && it.flag !== flag) return false;
      if (state !== 'all' && deriveStatus(it, snapshot).state !== state) return false;
      if (terms.length) {
        const hay = [it.id, it.title, it.summary, it.path || '', it.kind.join(' '), it.units.join(' ')].join(' ').toLowerCase();
        if (!terms.every(t => hay.includes(t))) return false;
      }
      return true;
    });
  }

  function groupItems(registry, items) {
    const out = [];
    for (const g of registry.groups) {
      const mine = items.filter(it => it.group === g.id);
      if (mine.length) out.push({group: g, items: mine});
    }
    return out;
  }

  function accessLabel(key) { return has(ACCESS, key) ? ACCESS[key] : key; }

  return Object.freeze({ACCESS, FLAGS, validateRegistry, deriveStatus, summarize, attention, filterItems, groupItems, accessLabel});
}));
