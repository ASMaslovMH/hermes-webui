(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ProjectPlanCore = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const STATUSES = ['todo', 'in_progress', 'blocked', 'done', 'deferred'];

  function requireValue(condition, field) {
    if (!condition) throw new Error('Некорректное поле плана: ' + field);
  }

  function record(value, field) {
    requireValue(value !== null && typeof value === 'object' && !Array.isArray(value), field);
  }

  function text(value, field, nonempty) {
    requireValue(typeof value === 'string' && (!nonempty || value.trim().length > 0), field);
  }

  function list(value, field) {
    requireValue(Array.isArray(value), field);
  }

  function texts(value, field) {
    list(value, field);
    value.forEach(item => text(item, field, true));
  }

  function fields(value, name, required, prose) {
    record(value, name);
    required.forEach(key => text(value[key], name + '.' + key, true));
    prose.forEach(key => text(value[key], name + '.' + key, false));
  }

  function isoDate(value, field) {
    // Check local calendar components as well as Date.parse: JS normalizes Feb 30.
    const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.exec(value);
    requireValue(Boolean(match) && Number.isFinite(Date.parse(value)), field);
    const local = new Date(match[1] + 'Z');
    requireValue(Number.isFinite(local.getTime()) && local.toISOString().slice(0, 19) === match[1], field);
  }

  function validatePlan(plan) {
    fields(plan, 'plan', ['id', 'title', 'updated_at'], ['summary']);
    requireValue(plan.schema_version === 1, 'schema_version');
    requireValue(plan.id === 'platform-roadmap', 'id');
    isoDate(plan.updated_at, 'updated_at');
    ['stages', 'tasks', 'inventory', 'decisions', 'history'].forEach(key => list(plan[key], key));
    plan.stages.forEach(stage => fields(stage, 'stage', ['id', 'title'], ['goal']));
    plan.tasks.forEach(task => {
      fields(task, 'task', ['id', 'stage', 'title', 'status', 'priority', 'owner', 'updated_at'],
        ['description', 'blocker', 'next_action']);
      ['depends_on', 'acceptance', 'evidence'].forEach(key => texts(task[key], 'task.' + key));
      requireValue(STATUSES.includes(task.status), 'task.status');
      requireValue(['P0', 'P1', 'P2'].includes(task.priority), 'task.priority');
      requireValue(task.status !== 'done' || task.evidence.length > 0, 'task.evidence: нет подтверждений');
      isoDate(task.updated_at, 'task.updated_at');
    });
    plan.inventory.forEach(item => {
      fields(item, 'inventory', ['id', 'name', 'state'], ['detail']);
      texts(item.evidence, 'inventory.evidence');
      requireValue(['reported', 'verified'].includes(item.state), 'inventory.state');
    });
    plan.decisions.forEach(item => {
      fields(item, 'decision', ['id', 'title', 'state'], ['detail']);
      requireValue(['agreed', 'proposed'].includes(item.state), 'decision.state');
    });
    plan.history.forEach(item => {
      fields(item, 'history', ['at', 'task_id', 'note'], []);
      isoDate(item.at, 'history.at');
    });
    const stageIds = new Set(plan.stages.map(stage => stage.id));
    const taskIds = new Set(plan.tasks.map(task => task.id));
    requireValue(stageIds.size === plan.stages.length, 'stages: повтор ID');
    requireValue(taskIds.size === plan.tasks.length, 'tasks: повтор ID');
    plan.tasks.forEach(task => {
      requireValue(stageIds.has(task.stage), 'task.stage: неизвестный этап');
      task.depends_on.forEach(id => requireValue(taskIds.has(id), 'task.depends_on: неизвестный ID'));
    });
    plan.history.forEach(item => requireValue(taskIds.has(item.task_id), 'history.task_id'));
    return plan;
  }

  function summarize(tasks) {
    list(tasks, 'tasks');
    const result = { total: tasks.length, active: 0, done: 0, todo: 0,
      in_progress: 0, blocked: 0, deferred: 0, percent: 0 };
    tasks.forEach(task => {
      requireValue(task && STATUSES.includes(task.status), 'task.status');
      result[task.status] += 1;
    });
    result.active = result.total - result.deferred;
    result.percent = result.active ? Math.floor(result.done / result.active * 100) : 0;
    return result;
  }

  function filterTasks(tasks, status, query) {
    list(tasks, 'tasks');
    requireValue(status === 'all' || STATUSES.includes(status), 'filter.status');
    text(query, 'filter.query', false);
    const needle = query.trim().toLowerCase();
    return tasks.filter(task => (status === 'all' || task.status === status) &&
      ['id', 'title', 'description', 'owner'].some(key => task[key].toLowerCase().includes(needle)));
  }

  return Object.freeze({ validatePlan, summarize, filterTasks });
}));
