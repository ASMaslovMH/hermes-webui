(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.SystemMapCore = api;
}(globalThis, function () {
  'use strict';
  const statuses = ['todo', 'in_progress', 'blocked', 'done', 'deferred'];
  function requireValue(ok, field) {
    if (!ok) throw new Error('Некорректная карта: ' + field);
  }
  function text(value) { return typeof value === 'string' && value.trim().length > 0; }
  function validateTopology(topology, plan) {
    requireValue(topology && topology.schema_version === 1, 'schema_version');
    requireValue(text(topology.updated_at) && Number.isFinite(Date.parse(topology.updated_at)), 'updated_at');
    for (const field of ['groups', 'nodes', 'edges']) requireValue(Array.isArray(topology[field]), field);
    requireValue(topology.groups.length > 0 && topology.nodes.length > 0, 'пустая схема');
    const groups = new Set();
    for (const group of topology.groups) {
      requireValue(group && text(group.id) && text(group.title) && !groups.has(group.id), 'group');
      groups.add(group.id);
    }
    const taskMap = new Map(plan.tasks.map(task => [task.id, task]));
    const nodes = new Set();
    for (const node of topology.nodes) {
      requireValue(node && text(node.id) && !nodes.has(node.id), 'node.id');
      requireValue(!Object.hasOwn(node, 'status'), 'node.status: статусы только в плане');
      nodes.add(node.id);
      requireValue(groups.has(node.group), 'node.group');
      for (const field of ['title', 'where', 'purpose', 'update', 'stage_note']) requireValue(text(node[field]), 'node.' + field);
      requireValue(Array.isArray(node.task_ids) && node.task_ids.length > 0, 'node.task_ids');
      requireValue(new Set(node.task_ids).size === node.task_ids.length, 'повтор task_id');
      for (const id of node.task_ids) requireValue(taskMap.has(id) && statuses.includes(taskMap.get(id).status), 'неизвестный task/status');
      requireValue(Array.isArray(node.evidence) && node.evidence.every(text), 'node.evidence');
    }
    requireValue(Array.isArray(topology.overview) && topology.overview.length > 1, 'overview');
    for (const step of topology.overview) requireValue(Array.isArray(step) && step.length > 0 && step.every(id => nodes.has(id)), 'overview.node');
    for (const edge of topology.edges) {
      requireValue(edge && nodes.has(edge.from) && nodes.has(edge.to) && edge.from !== edge.to, 'edge');
      requireValue(text(edge.label) && ['flow', 'backup', 'planned'].includes(edge.kind), 'edge.kind/label');
    }
    return topology;
  }
  function summarizeNode(node, plan) {
    const tasks = new Map(plan.tasks.map(task => [task.id, task]));
    const counts = {total: node.task_ids.length, done: 0, todo: 0, in_progress: 0, blocked: 0, deferred: 0};
    for (const id of node.task_ids) {
      const task = tasks.get(id);
      requireValue(task && statuses.includes(task.status), 'неизвестный task/status');
      counts[task.status]++;
    }
    counts.active = counts.total - counts.deferred;
    counts.status = counts.blocked ? 'blocked' : counts.in_progress ? 'in_progress' :
      counts.active === 0 ? 'deferred' : counts.done === counts.active ? 'done' : counts.done ? 'in_progress' : 'todo';
    return counts;
  }
  return Object.freeze({validateTopology, summarizeNode});
}));
