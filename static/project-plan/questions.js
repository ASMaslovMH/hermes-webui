(function () {
  'use strict';

  const g = globalThis;
  const Core = g.PlanQuestionsCore;
  const SAVE_DELAY_MS = 500;
  const POLL_MS = 3000;
  const IDLE_WORKER = { state: 'idle', qids: [], log_tail: '', error: null };

  function apiBase(location) {
    return new URL('../../api/extensions/project-plan/sidecar/api/', location.href).href;
  }

  function create(env) {
    const doc = env.document;
    const base = apiBase(env.location);
    const byId = id => doc.getElementById(id);
    const ui = {};
    ['qStatus', 'qBanner', 'qCounts', 'qFilter', 'qAcceptAll', 'qRunWorker', 'qWorker',
      'qList', 'qProcessed', 'qProcessedList'].forEach(id => { ui[id] = byId(id); });

    let destroyed = false;
    let questions = null;
    let today = '';
    let answers = {};
    let worker = IDLE_WORKER;
    let available = true;
    let filter = 'all';
    let polling = false;
    let pollTimer = null;
    const cards = new Map();
    const tasks = new Set();
    const listeners = [];

    function listen(target, type, fn) {
      target.addEventListener(type, fn);
      listeners.push(() => target.removeEventListener(type, fn));
    }

    function track(promise) {
      const done = promise.then(() => {}, () => {}).then(() => { tasks.delete(done); });
      tasks.add(done);
      return promise;
    }

    function el(tag, className, text) {
      const node = doc.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    }

    async function api(method, rel, body) {
      const init = { method, credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } };
      if (body !== undefined) init.body = JSON.stringify(body);
      const response = await env.fetch(base + rel, init);
      let data = null;
      try { data = await response.json(); } catch (error) { data = null; }
      if (!response.ok) {
        throw new Error(data && typeof data.error === 'string' && data.error ? data.error : 'HTTP ' + response.status);
      }
      if (data === null || typeof data !== 'object') throw new Error('Некорректный ответ сервиса');
      return data;
    }

    function answerOf(id) {
      return Object.prototype.hasOwnProperty.call(answers, id) ? answers[id] : null;
    }

    function hasChoice(id) {
      const a = answerOf(id);
      return !!a && a.choice !== null && a.choice !== undefined;
    }

    function statusText(a) {
      if (!a) return 'Нет ответа';
      if (a.status === 'processed') return 'Обработано: ' + (a.result === null || a.result === undefined ? '' : a.result);
      if (a.status === 'processing') return 'В обработке воркером';
      if (a.status === 'pending') return 'Сохранено · ждёт обработки';
      if (a.status === 'draft') return 'Черновик · ответ не выбран';
      return 'Нет ответа';
    }

    // ---------- баннер ----------
    function showBanner(text) {
      ui.qBanner.textContent = text;
      ui.qBanner.hidden = false;
    }

    function hideBanner() {
      ui.qBanner.textContent = '';
      ui.qBanner.hidden = true;
    }

    // ---------- карточки ----------
    function protectedCard(entry) {
      return entry.timer !== null || entry.busy || entry.el.contains(doc.activeElement);
    }

    function setDisabled(card, value) {
      card.querySelectorAll('input, textarea, select, button').forEach(f => { f.disabled = value; });
    }

    function syncText(entry) {
      const custom = entry.el.querySelector('input[value="custom"]');
      const hidden = !(custom && custom.checked);
      entry.text.hidden = hidden;
      entry.textLabel.hidden = hidden;
    }

    function choiceOf(entry) {
      const checked = entry.el.querySelector('input[type="radio"]:checked');
      if (!checked) return { choice: null, option_index: null };
      if (checked.value.indexOf('option:') === 0) {
        return { choice: 'option', option_index: parseInt(checked.value.slice(7), 10) };
      }
      return { choice: checked.value, option_index: null };
    }

    function badge(kind, text, deadline) {
      const node = el('span', 'q-badge', text);
      node.setAttribute('data-kind', kind);
      if (deadline) node.setAttribute('data-deadline', deadline);
      return node;
    }

    function choiceRadio(id, value, text) {
      const label = el('label', 'q-choice');
      const input = doc.createElement('input');
      input.type = 'radio';
      input.name = 'choice-' + id;
      input.value = value;
      label.append(input, el('span', '', text));
      return label;
    }

    function field(id, kind, caption) {
      const label = el('label', 'q-field-label', caption);
      const area = doc.createElement('textarea');
      area.className = 'q-' + kind;
      area.id = 'q-' + kind + '-' + id;
      label.htmlFor = area.id;
      return { label, area };
    }

    function buildCard(q) {
      const id = q.id;
      const card = el('article', 'q-card');
      card.setAttribute('data-question-id', id);
      const entry = { id, el: card, timer: null, busy: false, again: false };
      card.append(el('h3', 'q-title', id + ' · ' + q.title));
      const badges = el('div', 'q-badges');
      badges.append(badge('priority', 'Приоритет: ' + q.priority));
      if (q.due) badges.append(badge('due', 'Срок: ' + q.due, q.deadline));
      if (q.reversibleText !== null) badges.append(badge('reversible', 'Обратимо: ' + q.reversibleText));
      if (q.status === 'blocked') badges.append(badge('blocked', 'Заблокировано'));
      card.append(badges);
      if (q.body) card.append(el('div', 'q-body', q.body));
      if (q.blocker && q.blocker.trim()) card.append(el('p', 'q-blocker', 'Блокер: ' + q.blocker.trim()));

      const set = el('fieldset', 'q-choices');
      set.append(el('legend', '', 'Ответ'));
      if (q.recommendation !== null) {
        set.append(choiceRadio(id, 'recommendation', 'Принять рекомендацию: ' + q.recommendation));
      }
      q.options.forEach((text, i) => set.append(choiceRadio(id, 'option:' + i, text)));
      set.append(choiceRadio(id, 'custom', 'Свой ответ'), choiceRadio(id, 'defer', 'Отложить'));
      card.append(set);

      const text = field(id, 'text', 'Свой ответ');
      const comment = field(id, 'comment', 'Комментарий');
      entry.text = text.area;
      entry.textLabel = text.label;
      entry.comment = comment.area;
      card.append(text.label, text.area, comment.label, comment.area);
      const status = el('p', 'q-status');
      card.append(status);

      const a = answerOf(id);
      if (a) {
        let value = null;
        if (a.choice === 'option') {
          const i = a.option_index;
          if (Number.isInteger(i) && i >= 0 && i < q.options.length) value = 'option:' + i;
        } else if (a.choice) {
          value = a.choice;
        }
        const radio = value === null ? null : card.querySelector('input[type="radio"][value="' + value + '"]');
        if (radio) radio.checked = true;
        text.area.value = a.text || '';
        comment.area.value = a.comment || '';
      }
      status.textContent = statusText(a);
      syncText(entry);
      setDisabled(card, !available || !!(a && a.status === 'processing'));

      card.addEventListener('change', event => {
        if (event.target.type !== 'radio') return;
        syncText(entry);
        schedule(entry);
      });
      card.addEventListener('input', event => {
        if (event.target.tagName === 'TEXTAREA') schedule(entry);
      });
      return entry;
    }

    // ---------- автосохранение ----------
    function schedule(entry) {
      if (destroyed) return;
      if (entry.timer !== null) env.clearTimeout(entry.timer);
      entry.timer = env.setTimeout(() => {
        entry.timer = null;
        track(save(entry));
      }, SAVE_DELAY_MS);
    }

    function statusNode(entry) {
      return entry.el.querySelector('.q-status');
    }

    async function save(entry) {
      if (destroyed) return;
      if (entry.busy) { entry.again = true; return; }
      entry.busy = true;
      const sel = choiceOf(entry);
      const body = { choice: sel.choice, option_index: sel.option_index, text: entry.text.value, comment: entry.comment.value };
      statusNode(entry).textContent = 'Сохраняю…';
      try {
        const data = await api('PUT', 'answers/' + encodeURIComponent(entry.id), body);
        const answer = data.answer === undefined ? null : data.answer;
        if (answer === null) delete answers[entry.id]; else answers[entry.id] = answer;
        statusNode(entry).textContent = statusText(answer);
      } catch (error) {
        statusNode(entry).textContent = 'Не сохранено: ' + error.message;
      } finally {
        entry.busy = false;
      }
      if (destroyed) return;
      if (entry.again) {
        entry.again = false;
        schedule(entry);
      }
      renderToolbar();
    }

    // ---------- отрисовка ----------
    function acceptable() {
      return questions.filter(q => q.recommendation !== null && q.reversible === true &&
        !hasChoice(q.id) && !(answerOf(q.id) && answerOf(q.id).status === 'processing'));
    }

    function renderWorker() {
      const box = ui.qWorker;
      if (worker.state === 'running') {
        box.replaceChildren(el('span', '', 'Воркер работает · вопросов: ' + (worker.qids || []).length));
      } else if (worker.state === 'done') {
        box.replaceChildren(el('span', '', 'Воркер завершил работу'));
      } else if (worker.state === 'error') {
        box.replaceChildren(el('span', '', 'Ошибка воркера: ' + (worker.error || '')));
        if (worker.log_tail) box.append(el('pre', 'q-log', worker.log_tail));
      } else {
        box.replaceChildren(el('span', '', 'Воркер не запущен'));
      }
    }

    function renderToolbar() {
      if (destroyed || questions === null) return;
      const c = Core.counts(questions, answers);
      ui.qCounts.textContent = 'Открыто: ' + c.open + ' · с ответом: ' + c.answered + ' · ждёт обработки: ' + c.pending;
      ui.qStatus.textContent = c.open ? 'Вопросов: ' + c.open : 'Открытых вопросов нет';
      const n = acceptable().length;
      ui.qAcceptAll.textContent = 'Принять рекомендации (' + n + ')';
      ui.qAcceptAll.disabled = n === 0 || !available;
      ui.qRunWorker.textContent = 'Запустить воркера (' + c.pending + ')';
      ui.qRunWorker.disabled = c.pending === 0 || worker.state === 'running' || !available;
      renderWorker();
    }

    function renderList() {
      const shown = Core.filterQuestions(questions, answers, filter, today);
      const nodes = [];
      const keep = new Set();
      shown.forEach(q => {
        let entry = cards.get(q.id);
        if (entry && protectedCard(entry)) {
          setDisabled(entry.el, !available);
        } else {
          entry = buildCard(q);
          cards.set(q.id, entry);
        }
        keep.add(q.id);
        nodes.push(entry.el);
      });
      cards.forEach((entry, id) => {
        if (!keep.has(id) && !protectedCard(entry)) cards.delete(id);
      });
      if (!nodes.length) {
        nodes.push(el('p', 'q-empty', questions.length ? 'Нет вопросов по выбранному фильтру' : 'Открытых вопросов нет'));
      }
      const list = ui.qList;
      nodes.forEach((node, i) => {
        if (list.childNodes[i] !== node) list.insertBefore(node, list.childNodes[i] || null);
      });
      while (list.childNodes.length > nodes.length) list.removeChild(list.lastChild);
    }

    function summary(a) {
      if (a.choice === 'recommendation') return 'принята рекомендация';
      if (a.choice === 'option') return 'вариант ' + (Number(a.option_index) + 1);
      if (a.choice === 'custom') return a.text || '';
      if (a.choice === 'defer') return 'отложено';
      return '';
    }

    function renderProcessed() {
      const open = new Set(questions.map(q => q.id));
      const items = Object.keys(answers)
        .filter(id => answers[id] && answers[id].status === 'processed' && !open.has(id))
        .map(id => {
          const a = answers[id];
          const item = el('div', 'q-processed-item',
            id + ' · ' + summary(a) + ' — ' + (a.result === null || a.result === undefined ? '' : a.result));
          item.setAttribute('data-question-id', id);
          return item;
        });
      ui.qProcessedList.replaceChildren(...items);
      ui.qProcessed.hidden = items.length === 0;
    }

    function render() {
      if (destroyed || questions === null) return;
      renderToolbar();
      renderList();
      renderProcessed();
    }

    // ---------- сервис ----------
    async function loadState() {
      try {
        const data = await api('GET', 'state');
        answers = data.answers && typeof data.answers === 'object' ? data.answers : {};
        worker = data.worker && typeof data.worker === 'object' ? data.worker : IDLE_WORKER;
        available = true;
        hideBanner();
      } catch (error) {
        available = false;
        answers = {};
        showBanner('Ответы не сохраняются: сервис ответов недоступен (' + error.message + '). ' +
          'Разрешите расширение в Настройки → Расширения, затем обновите страницу (Ctrl+F5).');
      }
    }

    function ensurePoll() {
      if (destroyed || polling || worker.state !== 'running') return;
      polling = true;
      pollTimer = env.setTimeout(() => { pollTimer = null; track(pollTick()); }, POLL_MS);
    }

    async function pollTick() {
      if (destroyed) return;
      try {
        const data = await api('GET', 'worker');
        if (data.worker && typeof data.worker === 'object') worker = data.worker;
      } catch (error) { /* повторим на следующем тике */ }
      if (destroyed) return;
      if (worker.state === 'running') {
        pollTimer = env.setTimeout(() => { pollTimer = null; track(pollTick()); }, POLL_MS);
        renderToolbar();
        return;
      }
      polling = false;
      await loadState();
      render();
    }

    async function doPlan(plan) {
      today = Core.todayInDanang(env.now());
      questions = Core.openQuestions(plan, today);
      await loadState();
      render();
      ensurePoll();
    }

    async function runWorker() {
      try {
        const data = await api('POST', 'worker/run');
        if (data.worker && typeof data.worker === 'object') worker = data.worker;
      } catch (error) {
        showBanner(error.message);
      }
      renderToolbar();
      ensurePoll();
    }

    async function acceptAll() {
      const list = acceptable();
      if (!list.length || !available) return;
      if (!env.confirm('Принять рекомендацию в ' + list.length + ' вопросах?')) return;
      for (const q of list) {
        const a = answerOf(q.id);
        try {
          const data = await api('PUT', 'answers/' + encodeURIComponent(q.id), {
            choice: 'recommendation', option_index: null, text: a ? a.text || '' : '', comment: a ? a.comment || '' : ''
          });
          if (data.answer) answers[q.id] = data.answer; else delete answers[q.id];
        } catch (error) {
          showBanner('Не сохранено: ' + q.id + ': ' + error.message);
        }
      }
      render();
    }

    // ---------- подписки ----------
    function onPlan(plan) {
      return track(doPlan(plan));
    }

    listen(doc, 'project-plan:loaded', event => {
      onPlan(event.detail && event.detail.plan).catch(() => {});
    });
    listen(ui.qFilter, 'change', () => {
      filter = ui.qFilter.value;
      if (questions !== null) renderList();
    });
    listen(ui.qAcceptAll, 'click', () => { track(acceptAll()); });
    listen(ui.qRunWorker, 'click', () => { track(runWorker()); });

    async function idle() {
      while (tasks.size) await Promise.all([...tasks]);
    }

    function destroy() {
      destroyed = true;
      listeners.splice(0).forEach(off => off());
      cards.forEach(entry => {
        if (entry.timer !== null) env.clearTimeout(entry.timer);
        entry.timer = null;
      });
      if (pollTimer !== null) env.clearTimeout(pollTimer);
      pollTimer = null;
    }

    return { onPlan, idle, destroy };
  }

  g.PlanQuestionsUI = { create, apiBase };

  if (!g.__PLAN_QUESTIONS_MANUAL && g.document && g.document.getElementById('questions')) {
    const start = () => create({
      document: g.document,
      fetch: (...args) => g.fetch(...args),
      setTimeout: (...args) => g.setTimeout(...args),
      clearTimeout: (...args) => g.clearTimeout(...args),
      confirm: message => g.confirm(message),
      now: () => Date.now(),
      location: g.location
    });
    if (g.document.readyState === 'loading') g.document.addEventListener('DOMContentLoaded', start);
    else start();
  }
}());
