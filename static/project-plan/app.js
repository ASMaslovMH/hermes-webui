(function () {
  'use strict';

  const core = globalThis.ProjectPlanCore;
  const byId = id => document.getElementById(id);
  const ui = Object.fromEntries(['refresh', 'statusFilter', 'search', 'tasks', 'summary',
    'inventory', 'decisions', 'history', 'syncStatus', 'errorBanner', 'updatedAt',
    'planTitle', 'planSummary', 'resultCount'].map(id => [id, byId(id)]));
  // The static route is public. Plan data must ONLY use the authenticated route.
  const base = new URL('../../', location.href);
  const planURL = new URL('extensions/project-plan/plan.json', base);
  const POLL_MS = 60000;
  const REQUEST_TIMEOUT_MS = 10000;
  const labels = {
    todo: 'Не начато', in_progress: 'В работе', blocked: 'Заблокировано',
    done: 'Готово', deferred: 'Отложено / кандидат'
  };
  const dateFormat = new Intl.DateTimeFormat('ru-RU', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit',
    minute: '2-digit', second: '2-digit', timeZoneName: 'short'
  });
  let currentPlan = null;
  const openTasks = new Set();
  let inFlight = false;
  let pollTimer = null;
  let nextPollAt = 0;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function dateLabel(value) {
    return dateFormat.format(new Date(value));
  }

  function badge(status, label) {
    return el('span', 'badge ' + status, label);
  }

  function renderSummary(plan) {
    const counts = core.summarize(plan.tasks);
    const primary = el('div', 'metric');
    primary.append(el('span', 'metric-label', 'Основной план · готово / всего'),
      el('strong', 'metric-value', counts.done + ' / ' + counts.active),
      el('span', 'metric-hint', counts.percent + '% · записей всего: ' + counts.total));
    const progress = el('progress');
    progress.max = 100;
    progress.value = counts.percent;
    progress.setAttribute('aria-label', 'Основной план: ' + counts.percent + '%, без отложенных кандидатов');
    primary.append(progress);
    ui.summary.replaceChildren(primary);
    ['todo', 'in_progress', 'blocked', 'done', 'deferred'].forEach(status => {
      const metric = el('div', 'metric');
      metric.dataset.status = status;
      metric.append(el('span', 'metric-label', labels[status]),
        el('strong', 'metric-value', String(counts[status])));
      if (status === 'deferred') metric.append(el('span', 'metric-hint', 'Вне основного плана'));
      ui.summary.append(metric);
    });
    ui.summary.setAttribute('aria-busy', 'false');
  }

  function textList(items, emptyText) {
    if (!items.length) return el('p', 'muted', emptyText);
    const list = el('ul', 'evidence-list');
    items.forEach(item => list.append(el('li', '', item)));
    return list;
  }

  function detailBlock(title, content) {
    const block = el('section', 'detail-block');
    block.append(el('h4', '', title), content);
    return block;
  }

  function renderTask(task, taskMap) {
    const row = el('details', 'task-row');
    row.dataset.taskId = task.id;
    row.dataset.status = task.status;
    row.open = openTasks.has(task.id);
    row.addEventListener('toggle', () => {
      if (row.open) openTasks.add(task.id);
      else openTasks.delete(task.id);
    });
    const summary = el('summary', 'task-summary');
    const main = el('div', 'task-main');
    main.append(el('div', 'task-title', task.title));
    const meta = el('div', 'task-meta');
    meta.append(el('span', 'task-id', task.id), el('span', '', task.owner));
    main.append(meta);
    const nextPreview = el('p', 'task-next-preview');
    nextPreview.append(el('b', '', 'Дальше: '), el('span', '', task.next_action || 'Не указано в плане.'));
    main.append(nextPreview);
    const side = el('div', 'task-side');
    side.append(badge(task.status, labels[task.status]), el('span', 'priority', task.priority));
    summary.append(main, side);
    row.append(summary);
    const detail = el('div', 'task-detail');
    detail.append(el('p', 'task-description', task.description || 'Описание не указано.'),
      el('p', 'section-sub', 'Ответственный: ' + task.owner + ' · Обновлено: ' + dateLabel(task.updated_at)));
    const grid = el('div', 'detail-grid');
    grid.append(detailBlock('Следующее действие', el('p', '', task.next_action || 'Не указано в плане.')));
    if (task.blocker || task.status === 'blocked') {
      grid.append(detailBlock('Блокер', el('p', 'blocker-text', task.blocker || 'Причина не указана в плане.')));
    }
    grid.append(detailBlock('Критерии приёмки', textList(task.acceptance, 'Критерии пока не указаны.')),
      detailBlock('Подтверждения', textList(task.evidence, 'Подтверждения пока не приложены.')),
      detailBlock('Зависимости', textList(task.depends_on.map(id => {
        const dependency = taskMap.get(id);
        return id + ' · ' + dependency.title + ' · ' + labels[dependency.status];
      }), 'Нет зависимостей.')));
    detail.append(grid);
    row.append(detail);
    return row;
  }

  function renderTasks(plan) {
    ui.tasks.replaceChildren();
    const taskMap = new Map(plan.tasks.map(task => [task.id, task]));
    const filtered = core.filterTasks(plan.tasks, ui.statusFilter.value, ui.search.value);
    if (!filtered.length) {
      ui.tasks.append(el('p', 'empty-text', plan.tasks.length ?
        'Ничего не найдено. Измените статус или поисковый запрос.' : 'В плане пока нет задач.'));
    }
    plan.stages.forEach(stage => {
      const tasks = filtered.filter(task => task.stage === stage.id);
      if (!tasks.length) return;
      const group = el('section', 'stage');
      const heading = el('div', 'stage-heading');
      heading.append(el('h3', '', stage.title), el('p', 'stage-goal', stage.goal));
      group.append(heading);
      tasks.forEach(task => group.append(renderTask(task, taskMap)));
      ui.tasks.append(group);
    });
    ui.resultCount.textContent = 'Показано: ' + filtered.length + ' из ' + plan.tasks.length;
    ui.tasks.setAttribute('aria-busy', 'false');
  }

  function renderInventory(items) {
    ui.inventory.replaceChildren();
    if (!items.length) ui.inventory.append(el('p', 'empty-text', 'Инвентарь пока не описан.'));
    items.forEach(item => {
      const record = el('article', 'record');
      const heading = el('div', 'record-head');
      heading.append(el('h3', '', item.name), badge(item.state,
        item.state === 'verified' ? 'Проверено' : 'Со слов пользователя'));
      record.append(heading, el('p', '', item.detail),
        el('span', 'evidence-label', 'Подтверждения · ' + item.id),
        textList(item.evidence, 'Подтверждения пока не приложены.'));
      ui.inventory.append(record);
    });
  }

  function renderDecisions(items) {
    ui.decisions.replaceChildren();
    if (!items.length) ui.decisions.append(el('p', 'empty-text', 'Решения пока не записаны.'));
    items.forEach(item => {
      const record = el('article', 'record');
      const heading = el('div', 'record-head');
      heading.append(el('h3', '', item.title), badge(item.state,
        item.state === 'agreed' ? 'Согласовано с пользователем' : 'Предложение · не согласовано'));
      record.append(heading, el('p', '', item.detail), el('span', 'evidence-label', item.id));
      ui.decisions.append(record);
    });
  }

  function renderHistory(items) {
    ui.history.replaceChildren();
    if (!items.length) ui.history.append(el('li', 'empty-text', 'История пока пуста.'));
    items.slice().sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).forEach(item => {
      const entry = el('li', 'history-entry');
      const time = el('time', '', dateLabel(item.at));
      time.dateTime = item.at;
      const content = el('div');
      content.append(el('span', 'task-id', item.task_id), el('p', '', item.note));
      entry.append(time, content);
      ui.history.append(entry);
    });
  }

  function render(plan) {
    ui.planTitle.textContent = plan.title;
    ui.planSummary.textContent = plan.summary;
    renderSummary(plan);
    renderTasks(plan);
    renderInventory(plan.inventory);
    renderDecisions(plan.decisions);
    renderHistory(plan.history);
    ui.updatedAt.textContent = 'Версия плана: ' + dateLabel(plan.updated_at);
  }

  function showError(message) {
    currentPlan = null;
    openTasks.clear();
    ['summary', 'tasks', 'inventory', 'decisions'].forEach(id => {
      ui[id].replaceChildren(el('p', 'empty-text', 'Данные плана недоступны.'));
      ui[id].setAttribute('aria-busy', 'false');
    });
    ui.history.replaceChildren(el('li', 'empty-text', 'Данные плана недоступны.'));
    ui.planTitle.textContent = 'Общий источник для всех устройств';
    ui.planSummary.textContent = 'Данные плана недоступны.';
    ui.updatedAt.textContent = 'Версия плана: —';
    ui.resultCount.textContent = '—';
    ui.errorBanner.textContent = message;
    ui.errorBanner.hidden = false;
    ui.syncStatus.textContent = 'Данные устарели или недоступны · задачи и счётчики скрыты';
    document.body.dataset.state = 'stale';
    document.body.dataset.loaded = 'false';
    ui.statusFilter.disabled = true;
    ui.search.disabled = true;
  }

  function stopPoll() {
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = null;
  }

  function schedulePoll() {
    stopPoll();
    if (document.hidden || inFlight) return;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      if (!document.hidden) void refreshPlan();
    }, Math.max(0, nextPollAt - Date.now()));
  }

  async function refreshPlan() {
    if (inFlight) return;
    stopPoll();
    inFlight = true;
    nextPollAt = Date.now() + POLL_MS;
    document.body.dataset.loading = 'true';
    document.body.dataset.loaded = 'false';
    document.body.dataset.state = 'loading';
    ui.refresh.disabled = true;
    ui.statusFilter.disabled = true;
    ui.search.disabled = true;
    ui.summary.setAttribute('aria-busy', 'true');
    ui.tasks.setAttribute('aria-busy', 'true');
    ui.syncStatus.textContent = 'Чтение серверного плана…';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(planURL, {
        method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        headers: { Accept: 'application/json, text/plain;q=0.9' }, signal: controller.signal
      });
      if (response.status === 401 || response.status === 403) {
        throw new Error('Нет доступа к общему плану. Откройте «К чату», войдите в WebUI и нажмите «Обновить».');
      }
      if (response.redirected || response.type === 'opaqueredirect') {
        throw new Error('План не получен: переадресация запрещена. Проверьте вход в WebUI через «К чату».');
      }
      if (response.status === 404) {
        throw new Error('Файл общего плана ещё не опубликован в авторизованном источнике.');
      }
      if (!response.ok) throw new Error('Сервер вернул ошибку ' + response.status + '. План скрыт.');
      const type = (response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
      if (type !== 'application/json' && type !== 'text/plain') {
        throw new Error('Вместо JSON получен другой тип ответа. Проверьте вход в WebUI через «К чату».');
      }
      let data;
      try { data = await response.json(); }
      catch (error) { throw new Error('Файл общего плана не содержит корректный JSON.'); }
      const plan = core.validatePlan(data);
      currentPlan = plan;
      render(plan);
      if (typeof CustomEvent === 'function' && typeof document.dispatchEvent === 'function') document.dispatchEvent(new CustomEvent('project-plan:loaded', {detail: {plan}}));
      ui.errorBanner.hidden = true;
      ui.errorBanner.textContent = '';
      ui.syncStatus.textContent = 'Общий план получен · авторизованный источник WebUI';
      document.body.dataset.state = 'ready';
      document.body.dataset.loaded = 'true';
    } catch (error) {
      showError(controller.signal.aborted ? 'Истекло время ожидания ответа (10 с). Повторите обновление.' : error.name === 'TypeError' ?
        'Не удалось прочитать общий план. Проверьте сеть и вход в WebUI через «К чату».' : error.message);
    } finally {
      clearTimeout(timeout);
      inFlight = false;
      document.body.dataset.loading = 'false';
      ui.refresh.disabled = false;
      ui.statusFilter.disabled = !currentPlan;
      ui.search.disabled = !currentPlan;
      schedulePoll();
    }
  }

  ui.refresh.addEventListener('click', () => { void refreshPlan(); });
  ui.statusFilter.addEventListener('change', () => { if (currentPlan) renderTasks(currentPlan); });
  ui.search.addEventListener('input', () => { if (currentPlan) renderTasks(currentPlan); });
  document.addEventListener('visibilitychange', schedulePoll);
  if (document.hidden) {
    document.body.dataset.loading = 'false';
    document.body.dataset.state = 'paused';
    ui.syncStatus.textContent = 'Вкладка скрыта · чтение начнётся при возвращении';
  } else {
    void refreshPlan();
  }
}());
