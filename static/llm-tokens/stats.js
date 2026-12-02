/* LlmTokensStats: pure helpers for the "Расход Hermes" block. No DOM, no network. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.LlmTokensStats = api;
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const STATS_PATH = '/home/agents/.hermes/llm-stats/stats.json';
  const STALE_MS = 2700000;
  const RANGES = ['24h', '7d', '30d'];
  const ROLE_LABELS = { main: 'Основной агент', subagent: 'Субагенты', review: 'Фоновое ревью', compression: 'Сжатие контекста', vision: 'Зрение', title: 'Заголовки чатов' };
  const NBSP = '\u00a0';
  const isNum = v => typeof v === 'number' && Number.isFinite(v);
  const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
  const nz = v => (isNum(v) ? v : 0);
  const list = v => (Array.isArray(v) ? v : []);

  function statsUrl() { return 'api/media?path=' + encodeURIComponent(STATS_PATH); }

  function formatUsd(value) {
    if (!isNum(value) || value < 0) return '—';
    if (value === 0) return '$0';
    if (value < 100) return '$' + value.toFixed(2);
    return '$' + String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
  }

  function formatCount(value) {
    if (!isNum(value) || value < 0) return '—';
    if (value < 1000) return String(Math.round(value));
    let divisor = 1e9, unit = 'млрд';
    if (value < 1e6) { divisor = 1e3; unit = 'тыс.'; } else if (value < 1e9) { divisor = 1e6; unit = 'млн'; }
    const text = (value / divisor).toFixed(1).replace(/\.0$/, '').replace('.', ',');
    return text + NBSP + unit;
  }

  function roleLabel(role) {
    return typeof role === 'string' && Object.prototype.hasOwnProperty.call(ROLE_LABELS, role) ? ROLE_LABELS[role] : role;
  }

  function shareRows(rows, key = 'cost') {
    if (!Array.isArray(rows)) return [];
    const pos = row => { const v = row && row[key]; return isNum(v) && v > 0 ? v : 0; };
    const sum = rows.reduce((total, row) => total + pos(row), 0);
    return rows.map(row => ({ ...(isObj(row) ? row : {}), share: sum > 0 ? pos(row) / sum : 0 }));
  }

  function parseStats(payload, now = Date.now()) {
    const invalid = { state: 'invalid', generatedAt: null, ageMs: null, historyDays: null, ranges: {}, sessions: [] };
    if (!isObj(payload) || payload.schema !== 1 || !isNum(payload.generatedAt) || payload.generatedAt <= 0) return invalid;
    if (!isObj(payload.ranges) || !RANGES.every(r => isObj(payload.ranges[r]))) return invalid;
    const ageMs = Math.max(0, now - payload.generatedAt);
    return {
      state: ageMs > STALE_MS ? 'stale' : 'ok',
      generatedAt: payload.generatedAt,
      ageMs,
      historyDays: isNum(payload.historyDays) ? payload.historyDays : null,
      ranges: payload.ranges,
      sessions: Array.isArray(payload.sessions) ? payload.sessions : []
    };
  }

  function describeFinding(f) {
    if (!isObj(f)) return { severity: 'low', title: '', detail: '', action: '', saving: null };
    const severity = ['high', 'medium', 'low'].includes(f.severity) ? f.severity : 'low';
    const saving = isNum(f.saving) && f.saving > 0 ? f.saving : null;
    const m = isObj(f.metrics) ? f.metrics : {};
    const name = typeof f.sessionTitle === 'string' && f.sessionTitle ? '«' + f.sessionTitle + '»' : 'Сессия без названия';
    const n = x => (isNum(x) ? String(x) : '—');
    const model = typeof f.model === 'string' && f.model ? f.model : 'Модель';
    const whole = `Вся сессия — ${formatUsd(m.cost)}, это ${n(m.share)}% расхода за период.`;
    const rate = `${n(m.rate)}% ходов на этой модели (${n(m.events)} из ${n(m.turns)}).`;
    let title, detail, action;
    switch (f.kind) {
      case 'subagents':
        title = `${name} — субагенты съели ${formatUsd(f.saving)} (запусков: ${n(m.subagents)})`;
        detail = whole;
        action = 'Задать delegation.model и delegation.provider в config.yaml на модель дешевле: пустое значение наследует модель основного агента.';
        break;
      case 'percall':
        title = isNum(m.perCall) && isNum(m.typicalCall) && m.typicalCall > 0
          ? `${name} — вызов в ${Math.round(m.perCall / m.typicalCall)}× дороже обычного`
          : `${name} — вызовы заметно дороже обычного`;
        detail = `${formatUsd(m.perCall)} за вызов против ${formatUsd(m.typicalCall)}; вся сессия — ${formatUsd(m.cost)}.`;
        action = 'Контекст большой на каждом вызове. Начинать новый чат на естественных паузах или задать compression.proactive_prune_tokens (например, 48000).';
        break;
      case 'compaction':
        title = `${name} — сжатий контекста: ${n(m.compactions)}`;
        detail = whole;
        action = 'Начинать новый чат на естественных паузах и направить сжатие на модель поменьше (auxiliary.compression.model).';
        break;
      case 'failed':
        title = `${model} — ходов с ошибкой: ${n(m.events)}`;
        detail = rate;
        action = 'Смотреть список ошибок ниже: сбои пачкой по времени — это провайдер; размазаны — добавить fallback_providers в config.yaml.';
        break;
      case 'truncated':
        title = `${model} — ходов, упёршихся в лимит вывода: ${n(m.events)}`;
        detail = rate;
        action = 'Поднять лимит выходных токенов этой модели или сократить то, что попадает в контекст.';
        break;
      default:
        title = String(f.title || '');
        detail = '';
        action = String(f.action || '');
    }
    return { severity, title, detail, action, saving };
  }

  function rangeView(stats, range) {
    if (!isObj(stats) || stats.state === 'invalid' || !RANGES.includes(range)) return null;
    const r = isObj(stats.ranges) && isObj(stats.ranges[range]) ? stats.ranges[range] : {};
    const t = isObj(r.totals) ? r.totals : {};
    const requests = nz(t.requests), failed = nz(t.failed);
    const kpis = {
      cost: nz(t.cost), requests, failed,
      errorRate: requests === 0 ? 0 : failed / requests,
      tokens: nz(t.inputTokens) + nz(t.outputTokens) + nz(t.cacheReadTokens) + nz(t.cacheWriteTokens),
      cacheRate: nz(t.cacheRate), unpriced: nz(t.unpriced), sessions: nz(t.sessions)
    };
    const roles = shareRows(list(r.roles)).map(row => ({ ...row, label: roleLabel(row.role) }));
    const order = { high: 0, medium: 1, low: 2 };
    const findings = list(r.findings).map(raw => {
        const f = describeFinding(raw);
        if (f.saving !== null && f.saving > 0) {
          const kind = isObj(raw) ? raw.kind : undefined;
          f.impactLabel = kind === 'subagents' ? 'Расход на субагентов'
            : kind === 'compaction' ? 'Расход на сжатие контекста'
            : kind === 'percall' ? 'Сверх обычной стоимости'
            : 'Оценка по ценам API';
        }
        return f;
      })
      .map((f, i) => ({ f, i })).sort((a, b) => order[a.f.severity] - order[b.f.severity] || a.i - b.i).map(x => x.f);
    const savingTotal = Math.round(findings.reduce((s, f) => s + (f.saving === null ? 0 : f.saving), 0) * 100) / 100;
    const series = list(r.series);
    const maxCost = series.reduce((mx, s) => Math.max(mx, isObj(s) && isNum(s.cost) ? s.cost : 0), 0);
    return {
      kpis, roles,
      folders: shareRows(list(r.folders)),
      profiles: shareRows(list(r.profiles)),
      models: shareRows(list(r.models)),
      findings, savingTotal,
      quietChecks: list(r.checks).filter(c => isObj(c) && c.status === 'quiet').length,
      notes: list(r.notes),
      errors: list(r.errors),
      series: series.map(s => ({ ...(isObj(s) ? s : {}), height: maxCost > 0 && isObj(s) && isNum(s.cost) ? s.cost / maxCost : 0 }))
    };
  }

  return { STATS_PATH, STALE_MS, RANGES, ROLE_LABELS, statsUrl, formatUsd, formatCount, roleLabel, shareRows, parseStats, describeFinding, rangeView };
}));
