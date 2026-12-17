/* Projects catalog page. Strict-mode IIFE; DOM + textContent only (no HTML string injection).
   Fetches only the registry and the status snapshot, renders summary, attention bar, chips, search,
   groups (all open) and cards. Refresh: button + every 60 s (skipped when hidden), never overlapping. */
(function () {
  'use strict';
  const Core = globalThis.ProjectsCore;
  const base = new URL('../../', location.href);
  const $ = id => document.getElementById(id);
  const STATE_LABEL = {ok: 'Работает', idle: 'Спит', problem: 'Проблема', unknown: 'Нет данных'};
  const fmt = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh'});

  let registry = null, snapshot = null, inflight = false;
  const filter = {query: '', access: 'all', state: 'all', flag: 'all'};
  let chips = [];

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function fmtDate(v) {
    const d = new Date(v);
    return Number.isFinite(d.getTime()) ? fmt.format(d) : '—';
  }
  function setTime(id, v) {
    const n = $(id);
    n.textContent = v ? fmtDate(v) : '—';
    if (v && Number.isFinite(new Date(v).getTime())) n.setAttribute('datetime', v); else n.removeAttribute('datetime');
  }

  async function fetchJson(rel) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 10000);
    try {
      const res = await fetch(new URL(rel, base), {cache: 'no-store', credentials: 'same-origin', signal: ctl.signal});
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return await res.json();
    } finally {
      clearTimeout(timer);
    }
  }
  async function load() {
    const out = {registry: null, snapshot: null, error: null};
    try {
      out.registry = Core.validateRegistry(await fetchJson('extensions/project-plan/projects.json'));
    } catch (e) {
      out.error = e && e.message ? e.message : String(e);
      return out;
    }
    try {
      out.snapshot = await fetchJson('extensions/project-plan/projects-status.json');
    } catch (e) {
      out.snapshot = null;
    }
    return out;
  }

  function renderSummary(items) {
    const s = Core.summarize(items, snapshot);
    const box = $('summary');
    clear(box);
    const parts = [['ok', 'Работает', s.ok], ['idle', 'Спит', s.idle], ['problem', 'Проблемы', s.problem]];
    if (s.unknown > 0) parts.push(['unknown', 'Нет данных', s.unknown]);
    for (const [state, label, n] of parts) {
      const c = el('span', 'count');
      c.appendChild(el('span', 'dot ' + state));
      c.appendChild(el('span', '', label + ' ' + n));
      box.appendChild(c);
    }
  }

  function renderAttention(items) {
    const box = $('attention');
    clear(box);
    const list = Core.attention(items, snapshot);
    box.hidden = list.length === 0;
    if (!list.length) return;
    box.appendChild(el('h2', '', 'Требует внимания'));
    const ul = el('ul');
    for (const a of list) ul.appendChild(el('li', '', a.title + ' — ' + a.reasons.join('; ')));
    box.appendChild(ul);
  }

  function addList(parent, title, values, mono) {
    if (!values.length) return;
    parent.appendChild(el('h4', '', title));
    const ul = el('ul');
    for (const v of values) {
      const li = el('li');
      li.appendChild(el(mono ? 'code' : 'span', '', v));
      ul.appendChild(li);
    }
    parent.appendChild(ul);
  }

  function card(item) {
    const st = Core.deriveStatus(item, snapshot);
    const a = el('article', 'card');
    a.dataset.id = item.id;
    a.dataset.state = st.state;
    const head = el('div', 'card-head');
    const dot = el('span', 'dot ' + st.state);
    dot.setAttribute('aria-hidden', 'true');
    head.appendChild(dot);
    head.appendChild(el('h3', '', item.title));
    head.appendChild(el('span', 'state', STATE_LABEL[st.state]));
    a.appendChild(head);
    a.appendChild(el('p', 'summary-text', item.summary));
    const badges = el('div', 'badges');
    badges.appendChild(el('span', 'badge', Core.accessLabel(item.access)));
    for (const k of item.kind) badges.appendChild(el('span', 'badge kind', k));
    if (item.flag) badges.appendChild(el('span', 'badge flag', Core.FLAGS[item.flag] || item.flag));
    if (item.stage) badges.appendChild(el('span', 'badge stage', 'этап: ' + item.stage));
    a.appendChild(badges);
    if (item.url) {
      const link = el('a', 'open', 'Открыть ↗');
      link.href = item.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      a.appendChild(link);
    }
    const under = el('details', 'under');
    under.appendChild(el('summary', '', 'Под капотом'));
    addList(under, 'Юниты', item.units, true);
    addList(under, 'Cron', item.cron, true);
    if (item.path) addList(under, 'Путь', [item.path], true);
    addList(under, 'Статус', st.reasons, false);
    if (item.note) addList(under, 'Заметка', [item.note], false);
    a.appendChild(under);
    return a;
  }

  function renderGroups() {
    const box = $('groups');
    clear(box);
    const items = Core.filterItems(registry.items, snapshot, filter);
    const groups = Core.groupItems(registry, items);
    if (!groups.length) {
      box.appendChild(el('p', 'empty', 'Ничего не найдено'));
      return;
    }
    for (const g of groups) {
      const d = el('details', 'group');
      d.open = true;
      const sum = el('summary', '', g.group.title);
      sum.appendChild(el('span', 'n', String(g.items.length)));
      d.appendChild(sum);
      d.appendChild(el('p', 'blurb', g.group.blurb));
      const grid = el('div', 'grid');
      for (const it of g.items) grid.appendChild(card(it));
      d.appendChild(grid);
      box.appendChild(d);
    }
  }

  function chip(label, kind, value) {
    const b = el('button', 'chip', label);
    b.type = 'button';
    b.addEventListener('click', () => {
      filter[kind] = (kind !== 'state' && filter[kind] === value) ? 'all' : value;
      syncChips();
      renderView();
    });
    chips.push({b, kind, value});
    return b;
  }
  function syncChips() {
    for (const c of chips) c.b.setAttribute('aria-pressed', String(filter[c.kind] === c.value));
  }
  function buildFilters() {
    const box = $('filters');
    clear(box);
    chips = [];
    for (const [v, l] of [['all', 'Все'], ['ok', 'Работает'], ['idle', 'Спит'], ['problem', 'Проблемы']]) box.appendChild(chip(l, 'state', v));
    const present = new Set(registry.items.map(i => i.access));
    for (const key of Object.keys(Core.ACCESS)) if (present.has(key)) box.appendChild(chip(Core.accessLabel(key), 'access', key));
    for (const key of present) if (!Object.prototype.hasOwnProperty.call(Core.ACCESS, key)) box.appendChild(chip(Core.accessLabel(key), 'access', key));
    box.appendChild(chip('Дубли и кандидаты', 'flag', 'any'));
    syncChips();
  }

  function renderView() {
    renderSummary(registry.items);
    renderAttention(registry.items);
    renderGroups();
  }

  function showError(msg) {
    const b = $('errorBanner');
    b.textContent = msg;
    b.hidden = false;
  }

  async function refresh() {
    if (inflight) return;
    inflight = true;
    const btn = $('refresh');
    btn.disabled = true;
    try {
      const res = await load();
      if (res.error) {
        showError(res.error);
        $('syncStatus').textContent = 'Реестр недоступен';
        if (!registry) clear($('groups'));
        return;
      }
      $('errorBanner').hidden = true;
      const first = registry === null;
      registry = res.registry;
      snapshot = res.snapshot;
      $('syncStatus').textContent = snapshot ? 'Статус обновлён ' + fmtDate(snapshot.updated_at) : 'Снимок статуса недоступен — состояние неизвестно';
      setTime('registryUpdated', registry.updated_at);
      setTime('statusUpdated', snapshot ? snapshot.updated_at : '');
      if (first || !chips.length) buildFilters();
      renderView();
      document.body.dataset.loaded = 'true';
    } catch (e) {
      showError('Ошибка отображения: ' + (e && e.message ? e.message : String(e)));
    } finally {
      $('groups').setAttribute('aria-busy', 'false');
      btn.disabled = false;
      inflight = false;
    }
  }

  if (!Core) {
    showError('Не загрузился projects-core.js');
    $('groups').setAttribute('aria-busy', 'false');
    return;
  }
  $('search').addEventListener('input', e => {
    filter.query = e.target.value;
    if (registry) renderView();
  });
  $('refresh').addEventListener('click', refresh);
  setInterval(() => { if (!document.hidden) refresh(); }, 60000);
  refresh();
}());
