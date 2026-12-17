(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PlanQuestionsCore = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const LABELS = { 'рекомендация': 'recommendation', 'обратимо': 'reversible', 'срок': 'due', 'варианты': 'options' };
  const LABEL_RE = /^(?:[-*\u2022] )?([^:\s][^:]*?)\s*:(.*)$/;
  const OPTION_RE = /^(?:\d+[).]|[-*\u2022])\s+(\S.*)$/;
  const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})(?!\d)/;
  const ID_RE = /^Q-\d+$/;
  const OPEN_STATUSES = ['todo', 'in_progress', 'blocked'];
  const FILTERS = ['all', 'unanswered', 'answered', 'soon'];
  const PRIORITY_RANK = { P0: 0, P1: 1, P2: 2 };

  function labelOf(line) {
    const m = LABEL_RE.exec(line);
    if (!m) return null;
    const name = LABELS[m[1].toLowerCase()];
    return name ? { name, value: m[2].trim() } : null;
  }

  function parseQuestion(description) {
    if (typeof description !== 'string') throw new TypeError('description must be a string');
    const lines = description.split('\n').map(line => line.replace(/\r$/, ''));
    const found = {};
    const options = [];
    const body = [];
    let inOptions = false;
    for (const line of lines) {
      const label = labelOf(line);
      if (inOptions) {
        if (!label) {
          const m = line.trim() === '' ? null : OPTION_RE.exec(line);
          if (m && m[1].trim()) { options.push(m[1].trim()); continue; }
        }
        inOptions = false;
      }
      if (label) {
        if (label.name === 'options') {
          if (!('options' in found)) { found.options = true; inOptions = true; }
        } else if (!(label.name in found)) {
          found[label.name] = label.value;
        }
        continue;
      }
      body.push(line);
    }
    const out = [];
    for (const line of body) {
      if (line.trim() === '' && out.length && out[out.length - 1] === '') continue;
      out.push(line.trim() === '' ? '' : line);
    }
    const bodyText = out.join('\n').trim();

    const rec = found.recommendation;
    const rev = found.reversible;
    let reversible = null;
    if (typeof rev === 'string') {
      if (/^да(?![\p{L}\p{N}])/iu.test(rev)) reversible = true;
      else if (/^нет(?![\p{L}\p{N}])/iu.test(rev)) reversible = false;
    }
    let due = null;
    if (typeof found.due === 'string') {
      const m = DATE_RE.exec(found.due);
      if (m) {
        const mo = Number(m[2]);
        const d = Number(m[3]);
        if (mo >= 1 && mo <= 12 && d >= 1 && d <= 31) due = m[0];
      }
    }
    return {
      body: bodyText,
      recommendation: rec ? rec : null,
      reversible,
      reversibleText: typeof rev === 'string' ? rev : null,
      due,
      options
    };
  }

  function dayNumber(date) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
    if (!m) throw new RangeError('bad date: ' + date);
    return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86400000;
  }

  function deadlineClass(due, today) {
    if (due === null || due === undefined) return null;
    const diff = dayNumber(due) - dayNumber(today);
    if (diff < 0) return 'overdue';
    return diff <= 7 ? 'soon' : 'later';
  }

  function todayInDanang(nowMs) {
    return new Date(nowMs + 7 * 3600000).toISOString().slice(0, 10);
  }

  function rank(priority) {
    return Object.prototype.hasOwnProperty.call(PRIORITY_RANK, priority) ? PRIORITY_RANK[priority] : 3;
  }

  function openQuestions(plan, today) {
    if (plan === null || typeof plan !== 'object' || !Array.isArray(plan.tasks)) {
      throw new TypeError('plan.tasks must be an array');
    }
    const result = [];
    for (const t of plan.tasks) {
      if (!t || typeof t.id !== 'string' || !ID_RE.test(t.id)) continue;
      if (t.stage !== 'owner_questions' || OPEN_STATUSES.indexOf(t.status) < 0) continue;
      const parsed = parseQuestion(typeof t.description === 'string' ? t.description : '');
      result.push(Object.assign({
        id: t.id,
        number: parseInt(t.id.slice(2), 10),
        title: t.title,
        status: t.status,
        priority: t.priority,
        blocker: t.blocker,
        owner: t.owner
      }, parsed, { deadline: deadlineClass(parsed.due, today) }));
    }
    result.sort((a, b) => {
      if (a.due !== b.due) {
        if (a.due === null) return 1;
        if (b.due === null) return -1;
        return a.due < b.due ? -1 : 1;
      }
      return (rank(a.priority) - rank(b.priority)) || (a.number - b.number);
    });
    return result;
  }

  function hasChoice(answers, id) {
    const a = answers && Object.prototype.hasOwnProperty.call(answers, id) ? answers[id] : null;
    return !!a && a.choice !== null && a.choice !== undefined;
  }

  function counts(questions, answers) {
    let answered = 0;
    for (const q of questions) if (hasChoice(answers, q.id)) answered += 1;
    let pending = 0;
    let processing = 0;
    for (const key of Object.keys(answers || {})) {
      const status = answers[key] && answers[key].status;
      if (status === 'pending') pending += 1;
      else if (status === 'processing') processing += 1;
    }
    return { open: questions.length, answered, pending, processing, unanswered: questions.length - answered };
  }

  function filterQuestions(questions, answers, filter, today) {
    if (FILTERS.indexOf(filter) < 0) throw new RangeError('unknown filter: ' + filter);
    if (filter === 'all') return questions.slice();
    if (filter === 'unanswered') return questions.filter(q => !hasChoice(answers, q.id));
    if (filter === 'answered') return questions.filter(q => hasChoice(answers, q.id));
    return questions.filter(q => q.deadline === 'overdue' || q.deadline === 'soon');
  }

  return Object.freeze({ parseQuestion, deadlineClass, todayInDanang, openQuestions, counts, filterQuestions });
}));
