(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const canvas = $('mapCanvas');
  const dialog = $('nodeDialog');
  const base = new URL('../../', location.href);
  const labels = {done: '✓ Работы закрыты', in_progress: '◐ Есть открытые работы', blocked: '! Есть блокер', todo: '○ Не начато', deferred: '↗ Отложено'};
  const taskLabels = {done: 'Готово', in_progress: 'В работе', blocked: 'Заблокировано', todo: 'Не начато', deferred: 'Отложено'};
  const dateFormat = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh'});
  let topology = null;
  let plan = null;
  let inFlight = false;
  let timer = null;
  const cards = new Map();
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function badge(status, task) { return el('span', 'badge ' + status, task ? taskLabels[status] : labels[status]); }
  function detail(title, text) {
    const section = el('section', 'detail');
    section.append(el('h3', '', title), el('p', '', text));
    $('nodeDetails').append(section);
    return section;
  }
  function openNode(id) {
    if (!topology || !plan) return;
    const node = topology.nodes.find(item => item.id === id);
    $('nodeTitle').textContent = node.title;
    $('nodeDetails').replaceChildren();
    detail('Где настроено', node.where);
    detail('Для чего', node.purpose);
    detail('Как обновляется', node.update);
    detail('Краткий контекст · срез ' + dateFormat.format(new Date(topology.updated_at)), node.stage_note);
    const tasks = new Map(plan.tasks.map(task => [task.id, task]));
    const section = el('section', 'detail');
    section.append(el('h3', '', 'Этапы из общего плана'));
    const list = el('ul');
    for (const id of node.task_ids) {
      const task = tasks.get(id);
      const item = el('li');
      item.append(badge(task.status, true), document.createTextNode(task.id + ' · ' + task.title));
      list.append(item);
    }
    section.append(list);
    const planLink = el('a', 'button quiet', 'Задачи и следующие шаги → Общий план');
    planLink.href = 'index.html';
    section.append(planLink);
    $('nodeDetails').append(section);
    const connections = el('section', 'detail');
    connections.append(el('h3', '', 'Связи'));
    const buttons = el('div', 'connections');
    for (const edge of topology.edges.filter(edge => edge.from === id || edge.to === id)) {
      const targetId = edge.from === id ? edge.to : edge.from;
      const target = topology.nodes.find(node => node.id === targetId);
      const text = (edge.from === id ? '→ ' : '← ') + target.title + ' · ' + edge.label;
      const button = el('button', 'button quiet', text);
      button.type = 'button';
      button.addEventListener('click', () => openNode(targetId));
      buttons.append(button);
    }
    connections.append(buttons);
    $('nodeDetails').append(connections);
    detail('Основание описания', node.evidence.join(' · ')).lastElementChild.classList.add('sources');
    if (!dialog.open) dialog.showModal();
    drawEdges(id);
  }
  function drawEdges(selected) {
    canvas.querySelector('svg')?.remove();
    if (!topology || matchMedia('(max-width:760px)').matches) return;
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    const box = canvas.getBoundingClientRect();
    svg.setAttribute('viewBox', '0 0 ' + box.width + ' ' + box.height);
    svg.setAttribute('aria-hidden', 'true');
    const defs = document.createElementNS(ns, 'defs');
    const marker = document.createElementNS(ns, 'marker');
    for (const [key, value] of Object.entries({id: 'mapArrow', viewBox: '0 0 10 10', refX: '9', refY: '5', markerWidth: '5', markerHeight: '5', orient: 'auto-start-reverse'})) marker.setAttribute(key, value);
    const triangle = document.createElementNS(ns, 'path');
    triangle.setAttribute('d', 'M 0 0 L 10 5 L 0 10 z');
    triangle.setAttribute('fill', 'context-stroke');
    marker.append(triangle); defs.append(marker); svg.append(defs);
    for (const edge of topology.edges) {
      const a = cards.get(edge.from).getBoundingClientRect();
      const b = cards.get(edge.to).getBoundingClientRect();
      const forward = a.left < b.left;
      const x1 = (forward ? a.right : a.left) - box.left;
      const x2 = (forward ? b.left : b.right) - box.left;
      const y1 = a.top + 29 - box.top;
      const y2 = b.top + 29 - box.top;
      const direction = forward ? 1 : -1;
      const bend = Math.max(18, Math.min(100, Math.abs(x2 - x1) * .4));
      const path = document.createElementNS(ns, 'path');
      path.dataset.edge = edge.from + ':' + edge.to;
      path.dataset.kind = edge.kind;
      path.setAttribute('marker-end', 'url(#mapArrow)');
      path.setAttribute('d', `M ${x1} ${y1} C ${x1 + direction * bend} ${y1}, ${x2 - direction * bend} ${y2}, ${x2} ${y2}`);
      if (selected && (edge.from === selected || edge.to === selected)) path.classList.add('highlight');
      svg.append(path);
    }
    canvas.prepend(svg);
  }
  function render() {
    cards.clear();
    canvas.replaceChildren();
    $('mainFlow').replaceChildren(el('span', 'flow-label', 'Основной путь выпуска'));
    for (const [index, step] of topology.overview.entries()) {
      if (index) $('mainFlow').append(el('span', 'flow-arrow', '→'));
      const entry = el('div', 'flow-step');
      for (const id of step) {
        const node = topology.nodes.find(node => node.id === id);
        const button = el('button', 'button quiet', node.title);
        button.type = 'button';
        button.addEventListener('click', () => openNode(id));
        entry.append(button);
      }
      $('mainFlow').append(entry);
    }
    for (const group of topology.groups) {
      const section = el('section', 'group');
      section.append(el('h2', '', group.title));
      for (const node of topology.nodes.filter(node => node.group === group.id)) {
        const summary = SystemMapCore.summarizeNode(node, plan);
        const card = el('button', 'node');
        card.type = 'button';
        card.dataset.nodeId = node.id;
        card.dataset.done = summary.done;
        card.dataset.status = summary.status;
        card.setAttribute('aria-label', node.title + ' · ' + labels[summary.status] + ' · подробнее');
        card.append(el('span', 'node-title', node.title), el('span', 'node-place', node.where));
        const status = el('span', 'node-status');
        status.append(badge(summary.status), el('span', 'node-count', summary.done + '/' + summary.active + ' задач закрыто' + (summary.deferred ? ' · ' + summary.deferred + ' отложено' : '')));
        card.append(status);
        card.addEventListener('click', () => openNode(node.id));
        card.addEventListener('mouseenter', () => drawEdges(node.id));
        card.addEventListener('mouseleave', () => drawEdges());
        card.addEventListener('focus', () => drawEdges(node.id));
        card.addEventListener('blur', () => drawEdges());
        cards.set(node.id, card);
        section.append(card);
      }
      canvas.append(section);
    }
    $('topologyUpdated').textContent = dateFormat.format(new Date(topology.updated_at));
    $('planUpdated').textContent = dateFormat.format(new Date(plan.updated_at));
    $('mapCount').textContent = topology.nodes.length + ' узлов · ' + topology.edges.length + ' связей';
    $('errorBanner').hidden = true;
    $('syncStatus').textContent = 'Общий серверный источник · только чтение';
    document.body.dataset.loaded = 'true';
    drawEdges();
  }
  function clearPrivate() {
    topology = null; plan = null; cards.clear();
    canvas.replaceChildren();
    $('mainFlow').replaceChildren();
    if (dialog.open) dialog.close();
    $('nodeTitle').textContent = '';
    $('nodeDetails').replaceChildren();
    for (const id of ['topologyUpdated', 'planUpdated']) $(id).textContent = '—';
    $('mapCount').textContent = '';
    document.body.dataset.loaded = 'false';
  }
  async function refresh() {
    if (inFlight) return;
    inFlight = true; $('refresh').disabled = true;
    canvas.setAttribute('aria-busy', 'true');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      async function read(name) {
        const response = await fetch(new URL('extensions/project-plan/' + name, base), {cache: 'no-store', credentials: 'same-origin', signal: controller.signal});
        if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'Войдите в WebUI, затем обновите карту.' : 'HTTP ' + response.status);
        return response.json();
      }
      const [newPlan, newTopology] = await Promise.all([read('plan.json'), read('topology.json')]);
      ProjectPlanCore.validatePlan(newPlan);
      SystemMapCore.validateTopology(newTopology, newPlan);
      const openId = dialog.open && topology ? topology.nodes.find(node => node.title === $('nodeTitle').textContent)?.id : null;
      plan = newPlan; topology = newTopology;
      render();
      if (openId) openNode(openId);
    } catch (error) {
      controller.abort();
      clearPrivate();
      $('errorBanner').textContent = error.name === 'AbortError' ? 'Не удалось прочитать карту за 10 секунд. Нажмите «Обновить».' : 'Карта недоступна. ' + error.message;
      $('errorBanner').hidden = false;
      $('syncStatus').textContent = 'Данные не показаны: чтение не подтверждено';
    } finally {
      clearTimeout(timeout); inFlight = false; $('refresh').disabled = false;
      canvas.setAttribute('aria-busy', 'false');
    }
  }
  $('refresh').addEventListener('click', refresh);
  $('closeDialog').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => drawEdges());
  window.addEventListener('resize', () => drawEdges());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  timer = setInterval(() => { if (!document.hidden) refresh(); }, 60000);
  window.addEventListener('pagehide', () => clearInterval(timer), {once: true});
  refresh();
}());
