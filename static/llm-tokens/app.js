/* Native Hermes WebUI monitor. All remote operations are same-origin GETs. */
(function () {
  'use strict';
  const { connectedProviders, withAntigravity, normalizeQuota, estimateTokens, resetTimeline } = window.LlmTokensCore;
  const Stats = window.LlmTokensStats;
  const $ = id => document.getElementById(id);
  const base = new URL('../../', location.href);
  $('backLink').href = base.href;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const numbers = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
  const decimals = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
  const number = value => numbers.format(typeof value === 'number' && Number.isFinite(value) ? value : 0);
  const clock = date => new Date(date).toLocaleTimeString('ru-RU', { timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit' });
  const TZ = 'Asia/Ho_Chi_Minh'; // Дананг, UTC+7: все моменты сброса показываем в нём
  const stamp = date => new Date(date).toLocaleString('ru-RU', { timeZone: TZ, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  const dayTime = date => new Date(date).toLocaleString('ru-RU', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const clockDn = date => new Date(date).toLocaleTimeString('ru-RU', { timeZone: TZ, hour: '2-digit', minute: '2-digit' });
  const utcStamp = date => new Date(date).toLocaleString('ru-RU', { timeZone: 'UTC', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) + ' UTC';
  function span(ms) {
    const minutes = Math.max(1, Math.ceil(ms / 60000)), days = Math.floor(minutes / 1440), hours = Math.floor(minutes % 1440 / 60), rest = minutes % 60;
    return days ? `${days} д ${hours} ч` : hours ? `${hours} ч ${rest} мин` : `${rest} мин`;
  }
  let providers = [], history = null, usage = null, profile = 'default', generation = 0, budgets = Object.create(null), storageKey = '';
  let lastSuccess = null;
  const REFRESH_MS = 3600000; // автообновление раз в час; кнопка «Обновить» — по требованию
  const STALE_MS = 2 * REFRESH_MS + 300000; // снимок старше двух циклов считаем устаревшим

  async function get(path) {
    const response = await fetch(new URL(path, base), { method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(30000), headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'auth' : 'network');
    if (!(response.headers.get('content-type') || '').includes('application/json')) throw new Error('not-json');
    return response.json();
  }
  function banner(text) { $('errorBanner').textContent = text; $('errorBanner').hidden = !text; }
  function loadBudgets() {
    const nextKey = 'hermes:llm-tokens:v1:' + base.pathname + ':' + profile;
    if (storageKey === nextKey) return;
    storageKey = nextKey;
    budgets = Object.create(null);
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || '{}');
      if (saved && !Array.isArray(saved) && typeof saved === 'object') Object.assign(budgets, saved);
    } catch (_) { /* Unavailable browser storage never invents saved estimates. */ }
  }
  function storeBudgets() {
    try { localStorage.setItem(storageKey, JSON.stringify(budgets)); return true; }
    catch (_) { return false; }
  }
  function windowLabel(window) {
    if (window.scope === 'model' && window.model) return 'Неделя · ' + window.model;
    if (window.duration === 18000) return 'Окно 5 часов';
    if (window.duration === 604800) return 'Недельный лимит';
    if (window.duration === 86400) return 'Суточный лимит';
    const translations = { Session: 'Сессия', Weekly: 'Неделя', Daily: 'Сутки', Monthly: 'Месяц', 'Current session': 'Окно 5 часов', 'Current week': 'Недельный лимит' };
    return translations[window.label] || window.label;
  }
  function windowMarkup(window, fetchedAt) {
    const expired = (window.resetAt && Date.parse(window.resetAt) <= Date.now()) || (fetchedAt && Date.now() - Date.parse(fetchedAt) > STALE_MS);
    const level = window.remaining <= 10 ? 'low' : window.remaining <= 25 ? 'medium' : '';
    const label = windowLabel(window);
    const meter = expired ? '' : `<div class="meter ${level}" role="progressbar" aria-label="${esc(label)}: осталось" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${window.remaining}" data-fill="${window.remaining / 100}"><div class="meter-fill"></div></div>`;
    const reset = window.resetAt ? `<time datetime="${esc(window.resetAt)}" title="${esc(new Date(window.resetAt).toISOString())}">${esc(stamp(window.resetAt))}</time>` : 'не сообщается';
    const modelLimit = !expired && window.scope === 'model' && window.remaining === 0 ? '<div class="reset">Лимит модели исчерпан</div>' : '';
    const showModels = Array.isArray(window.models) && window.models.length > 0;
    const models = showModels ? `<div class="reset">Модели: ${esc(window.models.join(', '))}</div>` : '';
    return `<div class="window"><div class="window-label"><span>${esc(label)}</span><strong class="percent">${expired ? '—' : esc(decimals.format(window.remaining)) + '%'}<small>${expired ? 'обновить данные' : 'осталось'}</small></strong></div>${meter}${modelLimit}${models}<div class="reset">${expired ? 'Данные устарели · сброс ' : 'Сброс '}${reset}${window.resetAt && Date.parse(window.resetAt) > Date.now() ? ' · через ' + esc(span(Date.parse(window.resetAt) - Date.now())) : ''}</div></div>`;
  }
  const dollars = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const smallDollars = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 6 });
  const usd = value => value === null ? 'Не сообщается' : (value > 0 && value < 0.01 ? smallDollars : dollars).format(value);
  const fullStamp = date => new Date(date).toLocaleString('ru-RU', { timeZone: 'Asia/Ho_Chi_Minh', year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' (Дананг)';
  function quotaNotice(snapshot) {
    if (snapshot.state !== 'exhausted') return '';
    let message;
    if (snapshot.credits) {
      message = 'Денежный лимит API-ключа исчерпан. Увеличьте лимит ключа или дождитесь его сброса. Точное время сброса API не передаёт.';
    } else if (snapshot.retryAt && Date.parse(snapshot.retryAt) <= Date.now()) {
      message = 'Время сброса наступило. Ожидаем подтверждения от провайдера; доступ ещё не подтверждён.';
    } else if (snapshot.retryAt) {
      const wait = span(Date.parse(snapshot.retryAt) - Date.now());
      message = `Повторный доступ ожидается <time datetime="${esc(snapshot.retryAt)}">${esc(fullStamp(snapshot.retryAt))}</time> · через ${esc(wait)}. Восстановление подтвердим после обновления.`;
    } else {
      message = 'Повторный доступ: точное время восстановления провайдер не сообщил. Статус проверяется при обновлении; это не ошибка загрузки.';
    }
    const warning = snapshot.stale ? '<p><b>Последний известный статус.</b> Не удалось обновить данные; лимит мог измениться.</p>' : '';
    return `<div class="quota-notice${snapshot.stale ? ' stale-notice' : ''}" role="status"><strong>Лимит исчерпан</strong>${warning}<p>${message}</p></div>`;
  }
  function creditsMarkup(credits) {
    const cap = credits.uncapped ? 'Не задан' : usd(credits.limit);
    const note = credits.remaining === null ? '<p class="credit-note">Остаток по ключу не сообщается. Отсутствие лимита ключа не означает безлимитный баланс аккаунта.</p>' : '';
    return `<div class="credit-heading">Лимит API-ключа · USD</div><dl class="credits"><div><dt>Осталось</dt><dd>${esc(usd(credits.remaining))}</dd></div><div><dt>Лимит ключа</dt><dd>${esc(cap)}</dd></div><div><dt>Использовано</dt><dd>${esc(usd(credits.used))}</dd></div></dl>${note}`;
  }
  function paceText(row) {
    const pace = row.pace;
    if (pace.state === 'tight') return Date.parse(pace.exhaustAt) <= Date.now()
      ? '<span class="pace tight">По темпу лимит мог уже закончиться до сброса · нажмите «Обновить»</span>'
      : `<span class="pace tight">При текущем темпе лимит кончится ≈ ${esc(dayTime(pace.exhaustAt))}, раньше сброса</span>`;
    if (pace.state === 'ok') return `<span class="pace ok">Темп расхода: до сброса хватит (≈ ${esc(decimals.format(pace.projectedUsed))}% окна)</span>`;
    return '';
  }
  function renderTimeline() {
    const now = Date.now(), rows = resetTimeline(providers, now);
    $('timelineMeta').textContent = rows.length ? 'Дананг, UTC+7' : '';
    if (!rows.length) { $('timeline').innerHTML = '<p class="empty-text">Нет данных о сбросах: провайдеры пока не сообщили окна лимитов.</p>'; return; }
    const nextIndex = rows.findIndex(row => row.msLeft !== null && row.msLeft > 0);
    $('timeline').innerHTML = rows.map((row, index) => {
      const label = windowLabel({ ...row.window, label: row.label, duration: row.seconds });
      let when;
      if (row.msLeft === null) when = '<div class="tl-when"><strong class="tl-count unknown">неизвестно</strong><span>провайдер не сообщил время сброса</span></div>';
      else if (row.msLeft <= 0) when = `<div class="tl-when"><strong class="tl-count unknown">наступил</strong><span>${esc(dayTime(row.resetAt))} · ждём новых данных</span></div>`;
      else when = `<div class="tl-when"><strong class="tl-count">через ${esc(span(row.msLeft))}</strong><span><time datetime="${esc(row.resetAt)}">${esc(dayTime(row.resetAt))}</time> · ${esc(utcStamp(row.resetAt))}</span></div>`;
      const state = row.blocked ? '<span class="badge error">ЛИМИТ</span>' : '<span class="tl-left">' + esc(decimals.format(row.remaining)) + '% <small>осталось</small></span>';
      const elapsed = row.seconds && row.msLeft !== null && row.msLeft > 0 ? Math.min(1, Math.max(0, 1 - row.msLeft / (row.seconds * 1000))) : null;
      const track = elapsed === null ? '' : `<div class="tl-track" role="img" aria-label="Прошло ${Math.round(elapsed * 100)}% окна" data-fill="${elapsed}"><div class="meter-fill"></div></div>`;
      const elapsedText = elapsed === null ? '' : `<span class="pace">Окно прошло на ${Math.round(elapsed * 100)}%</span>`;
      const paceLine = [elapsedText, paceText(row)].filter(Boolean).join(' · ');
      return `<div class="tl-row${index === nextIndex ? ' next' : ''}${row.blocked ? ' blocked' : ''}"><div class="tl-name"><b>${esc(row.provider)}</b><span>${esc(label)}${index === nextIndex ? ' · <em>ближайший</em>' : ''}</span></div>${when}<div class="tl-state">${state}</div>${track}${paceLine ? '<div class="tl-pace">' + paceLine + '</div>' : ''}</div>`;
    }).join('');
    document.querySelectorAll('#timeline [data-fill]').forEach(el => el.style.setProperty('--fill', el.dataset.fill));
  }
  function renderProviders() {
    $('providerCount').textContent = providers.length ? `${providers.length} подключено` : 'Нет подключений';
    $('providers').innerHTML = providers.length ? providers.map(provider => {
      const snapshot = provider.quota;
      const claudeCode = provider.connection === 'claude-code';
      const agyCli = provider.connection === 'agy-cli';
      const subtitle = [snapshot && snapshot.plan, claudeCode ? 'Подписка · Claude Code' : null, agyCli ? 'Подписка · Antigravity CLI' : null, provider.active ? 'Текущий провайдер' : (claudeCode || agyCli) ? null : 'Подключён в Hermes'].filter(Boolean).join(' · ');
      const marks = { 'openai-codex': 'O', gemini: 'G', solstice: 'S', anthropic: 'C', nous: 'N', antigravity: 'A', openrouter: 'OR' };
      const identity = `<div class="provider-identity"><span class="provider-mark" aria-hidden="true">${esc(marks[provider.id] || provider.name.slice(0, 2))}</span><div><h3>${esc(provider.name)}</h3><div class="provider-sub">${esc(subtitle)}</div></div></div>`;
      if (!snapshot || !snapshot.known) {
        const error = snapshot && snapshot.state === 'error';
        return `<article class="provider unknown-provider" data-provider="${esc(provider.id)}">${identity}<div class="unknown-value"><strong>${!snapshot ? 'Загрузка…' : error ? 'Нет данных' : 'Неизвестно'}</strong><span>${!snapshot ? 'Читаем состояние' : error ? 'Не удалось получить лимиты' : 'Численный остаток не доступен'}</span></div></article>`;
      }
      const source = snapshot.credits ? 'Данные OpenRouter · лимит ключа, не баланс аккаунта' : snapshot.accounts > 1 ? `Лучший остаток из ${snapshot.accounts} аккаунтов · не сумма` : provider.id === 'anthropic' ? 'Данные Claude · окна подписки' : 'Данные провайдера · общий лимит';
      const content = snapshot.credits ? creditsMarkup(snapshot.credits) : snapshot.windows.length ? `<div class="windows">${snapshot.windows.map(window => windowMarkup(window, snapshot.fetchedAt)).join('')}</div>` : '';
      return `<article class="provider${snapshot.state === 'exhausted' ? ' exhausted-provider' : ''}" data-provider="${esc(provider.id)}" data-quota-state="${esc(snapshot.state)}"><div class="provider-head">${identity}<span class="badge ${snapshot.state === 'exhausted' ? 'error' : 'live'}">${snapshot.state === 'exhausted' ? 'ЛИМИТ' : 'API'}</span></div>${quotaNotice(snapshot)}${content}<div class="provider-foot"><span>${esc(source)}</span><span>${snapshot.fetchedAt ? 'Проверено ' + esc(clock(snapshot.fetchedAt)) : ''}</span></div></article>`;
    }).join('') : '<div class="loading-state">Подключите провайдера в настройках Hermes. Ключи на этой странице не запрашиваются.</div>';
    document.querySelectorAll('[data-fill]').forEach(el => el.style.setProperty('--fill', el.dataset.fill));
    renderTimeline();
  }
  function currentModelTotal(model) {
    if (!history) return null;
    const row = history.models.find(value => value.model === model);
    return row && Number.isSafeInteger(row.total_tokens) ? row.total_tokens : (row ? null : 0);
  }
  function renderEstimates() {
    const entries = Object.entries(budgets);
    $('estimates').innerHTML = entries.length ? entries.map(([model, calibration]) => {
      const estimate = estimateTokens(calibration, currentModelTotal(model));
      const amount = estimate.state === 'estimated' ? '≈ ' + number(estimate.remaining) : '—';
      const description = estimate.state === 'estimated' ? `С начала ориентира учтено ${number(estimate.usedSinceStart)} токенов` : estimate.state === 'stale' ? 'Счётчик изменился: задайте новый ориентир' : 'Нет данных для оценки';
      return `<div class="estimate-row"><div><div class="estimate-model">${esc(model)} <span class="badge estimate">ОЦЕНКА</span></div><div class="muted">${esc(description)}</div></div><div class="estimate-right"><strong class="estimate-amount">${esc(amount)}</strong><button class="icon-button remove-budget" type="button" data-model="${esc(model)}" aria-label="Удалить ориентир">×</button></div></div>`;
    }).join('') : '<p class="empty-text">Ориентиры не заданы. Подписки не пересчитываются из процентов в токены автоматически.</p>';
    $('estimates').querySelectorAll('.remove-budget').forEach(button => button.addEventListener('click', () => {
      const model = button.dataset.model;
      const previous = budgets[model];
      delete budgets[model];
      if (!storeBudgets()) { budgets[model] = previous; banner('Браузер не разрешил сохранить изменение ориентира.'); }
      renderEstimates();
    }));
  }
  function renderUsage() {
    if (!usage) {
      $('totalTokens').textContent = '—'; $('usageMeta').textContent = 'Статистика недоступна';
      $('chart').replaceChildren();
      $('modelRows').innerHTML = '<tr><td colspan="6" class="empty-text">Не удалось загрузить расход. Это не означает нулевой расход.</td></tr>';
      return;
    }
    $('totalTokens').textContent = number(usage.total_tokens);
    $('usageMeta').textContent = `${number(usage.total_sessions)} сессий · ${usage.period_days} дн.`;
    const models = [...usage.models].sort((a, b) => b.total_tokens - a.total_tokens);
    $('modelRows').innerHTML = models.length ? models.map(model => `<tr><td>${esc(model.model)}</td><td class="number">${number(model.input_tokens)}</td><td class="number">${number(model.cache_read_tokens)}</td><td class="number">${number(model.output_tokens)}</td><td class="number">${number(model.total_tokens)}</td><td class="number">${number(model.sessions)}</td></tr>`).join('') : '<tr><td colspan="6" class="empty-text">За выбранный период нет учтённых сессий.</td></tr>';
    const daily = Array.isArray(usage.daily_tokens) ? usage.daily_tokens : [];
    const maximum = Math.max(1, ...daily.map(day => day.input_tokens + day.output_tokens));
    $('chart').innerHTML = daily.map((day, index) => {
      const total = day.input_tokens + day.output_tokens;
      const label = String(day.date).slice(5).split('-').reverse().join('.');
      return `<div class="chart-col" title="${esc(day.date)} · ${number(total)} токенов"><div class="bar-area"><div class="bar" data-height="${total / maximum}"></div></div><span class="chart-label">${daily.length <= 10 || index % 5 === 0 || index === daily.length - 1 ? esc(label) : ''}</span></div>`;
    }).join('');
    $('chart').querySelectorAll('[data-height]').forEach(el => el.style.setProperty('--height', el.dataset.height));
  }
  // ---- Расход Hermes: независимый блок, читает приватный JSON через statsUrl() ----
  let statsData = null, statsFailure = '', statsRun = 0;
  const statsBlocks = ['statsKpis', 'statsFindings', 'statsRoles', 'statsFolders', 'statsProfiles', 'statsModels', 'statsSessions', 'statsChart', 'statsErrors'];
  const usdText = value => Stats.formatUsd(value);
  const pct = value => decimals.format(Math.round((Number.isFinite(value) ? value : 0) * 1000) / 10) + '%';
  function statsClear(message) {
    statsBlocks.forEach(id => { $(id).innerHTML = ''; });
    $('statsMeta').textContent = message;
  }
  function shareList(rows, label) {
    if (!rows.length) return '<p class="empty-text">Нет данных за период.</p>';
    return rows.map(row => `<div class="share-row"><span class="share-label" title="${esc(label(row))}">${esc(label(row))}</span><span class="share-track"><span class="share-fill" data-share="${esc(row.share)}"></span></span><b class="share-sum">${esc(usdText(row.cost))}</b></div>`).join('');
  }
  function renderStats() {
    if (!statsData) { statsClear(statsFailure || 'Статистика ещё не собрана или недоступна'); return; }
    if (statsData.state === 'invalid') { statsClear('Файл статистики в неизвестном формате'); return; }
    const view = Stats.rangeView(statsData, $('statsRange').value);
    if (!view) { statsClear('Файл статистики в неизвестном формате'); return; }
    $('statsMeta').textContent = `Собрано ${stamp(statsData.generatedAt)} · Дананг (UTC+7)${statsData.historyDays === null ? '' : ' · история ' + number(statsData.historyDays) + ' дн.'}${statsData.state === 'stale' ? ' · устарело' : ''}`;
    const k = view.kpis;
    const cards = [
      ['Эквивалент расхода', usdText(k.cost), 'по ценам API'],
      ['Запросы', Stats.formatCount(k.requests), `ошибок: ${Stats.formatCount(k.failed)} (${pct(k.errorRate)})`],
      ['Токены', Stats.formatCount(k.tokens), 'вход + выход + кэш'],
      ['Доля кэша', pct(k.cacheRate), 'чтение из кэша'],
      ['Сессии', Stats.formatCount(k.sessions), 'за период']
    ];
    if (k.unpriced > 0) cards.push(['Без цены', Stats.formatCount(k.unpriced), 'запросов не оценены']);
    $('statsKpis').innerHTML = cards.map(([name, value, note]) => `<div class="kpi"><span class="muted">${esc(name)}</span><strong>${esc(value)}</strong><span class="muted">${esc(note)}</span></div>`).join('');
    $('statsFindings').innerHTML = (view.findings.length ? view.findings.map(f => `<article class="finding finding-${esc(f.severity)}"><div class="finding-body"><h4>${esc(f.title)}</h4>${f.detail ? `<p>${esc(f.detail)}</p>` : ''}<p class="finding-action">${esc(f.action)}</p></div>${f.saving !== null ? `<div class="finding-saving"><strong>${esc(usdText(f.saving))}</strong><span>${esc(f.impactLabel)}</span></div>` : ''}</article>`).join('') : '<p class="empty-text">Замечаний за период нет.</p>') + view.notes.map(note => `<p class="fineprint">${esc(note)}</p>`).join('');
    $('statsRoles').innerHTML = shareList(view.roles, row => row.label);
    $('statsFolders').innerHTML = shareList(view.folders, row => row.folder);
    $('statsProfiles').innerHTML = shareList(view.profiles, row => row.profile);
    $('statsModels').innerHTML = view.models.length ? view.models.map(m => `<tr><td>${esc(m.model)}</td><td>${esc(m.provider)}</td><td class="number">${esc(Stats.formatCount(m.requests))}</td><td class="number">${esc(Stats.formatCount(m.failed))}</td><td class="number">${esc(Stats.formatCount(m.inputTokens))}</td><td class="number">${esc(Stats.formatCount(m.cacheReadTokens))}</td><td class="number">${esc(Stats.formatCount(m.outputTokens))}</td><td class="number">${m.unpriced > 0 ? 'нет цены' : esc(usdText(m.cost))}</td></tr>`).join('') : '<tr><td colspan="8" class="empty-text">Нет данных за период.</td></tr>';
    $('statsSessions').innerHTML = statsData.sessions.length ? statsData.sessions.map(s => `<tr><td class="wrap">${esc(s.title)}</td><td>${esc(s.folder)}</td><td class="number">${esc(Stats.formatCount(s.requests))}</td><td class="number">${esc(Stats.formatCount(s.subagents))}</td><td class="number">${esc(usdText(s.cost))}</td></tr>`).join('') : '<tr><td colspan="5" class="empty-text">Нет сессий с ценой.</td></tr>';
    const hourly = $('statsRange').value === '24h';
    const barLabel = t => new Date(t).toLocaleString('ru-RU', hourly ? { timeZone: TZ, hour: '2-digit', minute: '2-digit' } : { timeZone: TZ, day: '2-digit', month: '2-digit' });
    const step = Math.max(1, Math.ceil(view.series.length / 8));
    $('statsChart').innerHTML = view.series.map((s, index) => `<div class="chart-col" title="${esc(stamp(s.t))} · ${esc(usdText(s.cost))} · запросов: ${esc(number(s.requests))}"><div class="bar-area"><div class="bar${s.errors > 0 ? ' has-errors' : ''}" data-height="${esc(s.height)}"></div></div><span class="chart-label">${index % step === 0 ? esc(barLabel(s.t)) : ''}</span></div>`).join('');
    $('statsErrors').innerHTML = view.errors.length ? view.errors.map(e => `<div class="stats-error"><time>${esc(stamp(e.t))}</time><b>${esc(e.model)}</b><span class="badge error">${esc(e.reason)}</span><span class="stats-error-msg">${esc(e.message)}</span></div>`).join('') : '<p class="empty-text">Ошибок за период нет.</p>';
    $('statsSection').querySelectorAll('[data-share]').forEach(el => el.style.setProperty('--share', el.dataset.share));
    $('statsChart').querySelectorAll('[data-height]').forEach(el => el.style.setProperty('--height', el.dataset.height));
  }
  async function loadStats() {
    const run = ++statsRun;
    try {
      const payload = await get(Stats.statsUrl());
      if (run !== statsRun) return;
      statsData = Stats.parseStats(payload);
      statsFailure = '';
    } catch (_) {
      if (run !== statsRun) return;
      statsData = null; statsFailure = '';
    }
    renderStats();
  }
  async function refresh(force = false) {
    const run = ++generation;
    loadStats();
    document.body.dataset.loading = 'true'; $('refresh').disabled = true; $('addBudget').disabled = true;
    $('syncStatus').textContent = 'Обновляем лимиты и расход…'; banner('');
    try {
      const days = $('period').value;
      const results = await Promise.allSettled([get('api/providers'), get('api/profile/active'), get('api/insights?days=' + days), get('api/insights?days=365')]);
      if (run !== generation) return;
      const [providerResult, profileResult, usageResult, historyResult] = results;
      if (providerResult.status !== 'fulfilled' || !Array.isArray(providerResult.value.providers) || profileResult.status !== 'fulfilled') throw new Error('discovery');
      const nextProfile = String(profileResult.value.name || 'default');
      const previous = nextProfile === profile ? new Map(providers.map(provider => [provider.id, provider.quota])) : new Map();
      profile = nextProfile; $('profileName').textContent = profile; loadBudgets();
      const sharedClaudeLogin = profile === 'default';
      providers = withAntigravity(connectedProviders(providerResult.value, sharedClaudeLogin ? { anthropic: previous.get('anthropic') } : {}, { sharedClaudeLogin }));
      providers.forEach(provider => { provider.quota = previous.get(provider.id); });
      usage = usageResult.status === 'fulfilled' && Array.isArray(usageResult.value.models) ? usageResult.value : null;
      history = historyResult.status === 'fulfilled' && Array.isArray(historyResult.value.models) ? historyResult.value : null;
      renderProviders(); renderUsage(); renderEstimates();
      const quotaProviders = providers.map(provider => provider.id);
      // A Claude Code login is not an Anthropic API key. Confirm it through the
      // native read-only quota endpoint; never import it into another profile.
      if (profile === 'default' && !quotaProviders.includes('anthropic') && providerResult.value.providers.some(provider => provider && provider.id === 'anthropic')) quotaProviders.push('anthropic');
      const snapshots = await Promise.all(quotaProviders.map(async id => {
        let next;
        try { next = normalizeQuota(await get('api/provider/quota?provider=' + encodeURIComponent(id) + (force ? '&refresh=1' : ''))); }
        catch (error) { next = normalizeQuota({ provider: id, ok: false, status: error.message === 'auth' ? 'invalid_key' : 'error' }); }
        // Keep only an observed quota stop across transient outages, never a stale positive balance.
        const old = previous.get(id);
        if (next.state === 'error' && next.errorKind !== 'auth' && old && old.state === 'exhausted') {
          return { ...old, stale: true };
        }
        return next;
      }));
      if (run !== generation) return;
      const byId = new Map(quotaProviders.map((id, index) => [id, snapshots[index]]));
      const claude = byId.get('anthropic');
      providers = withAntigravity(connectedProviders(providerResult.value, sharedClaudeLogin ? { anthropic: claude && claude.known ? claude : previous.get('anthropic') } : {}, { sharedClaudeLogin }));
      providers.forEach(provider => { provider.quota = byId.get(provider.id); });
      renderProviders();
      const failed = providers.filter(provider => provider.quota.state === 'error' || provider.quota.stale).length;
      const known = providers.filter(provider => provider.quota.known).length;
      const exhausted = providers.filter(provider => provider.quota.state === 'exhausted').length;
      $('syncStatus').textContent = `${known} из ${providers.length}: состояние получено${exhausted ? ' · лимит исчерпан: ' + exhausted : ''}${failed ? ' · есть ошибки чтения' : ''}`;
      $('statusDot').classList.toggle('ready', !failed);
      if (!usage || !history) banner('Лимиты показаны отдельно. Часть статистики расхода не загрузилась; оценка токенов может быть недоступна.');
      lastSuccess = Date.now();
      $('lastUpdated').textContent = 'Обновлено ' + stamp(lastSuccess) + ' · Дананг (UTC+7)';
      $('addBudget').disabled = !history;
      document.body.dataset.loaded = 'true';
    } catch (_) {
      if (run !== generation) return;
      providers = []; usage = null; history = null;
      $('providers').innerHTML = '<div class="loading-state">Лимиты не загружены. Проверьте подключение и авторизацию в WebUI.</div>';
      $('providerCount').textContent = 'Нет данных';
      renderUsage(); renderEstimates();
      $('syncStatus').textContent = 'Не удалось обновить данные'; $('statusDot').classList.remove('ready');
      banner('Не удалось прочитать данные WebUI. Откройте «К чату», проверьте вход и повторите обновление. Ранее полученные лимиты скрыты.');
    } finally {
      if (run === generation) { document.body.dataset.loading = 'false'; $('refresh').disabled = false; }
    }
  }
  function openBudget() {
    if (!history) return;
    const all = [...new Set([...history.models.map(model => model.model), ...providers.flatMap(provider => provider.models)])];
    $('budgetModel').innerHTML = all.map(model => `<option value="${esc(model)}">${esc(model)}</option>`).join('');
    $('tokenBudget').value = ''; $('budgetError').hidden = true;
    $('budgetDialog').showModal();
  }
  $('budgetForm').addEventListener('submit', event => {
    event.preventDefault();
    const model = $('budgetModel').value, remainingAtStart = Number($('tokenBudget').value), baseline = currentModelTotal(model);
    if (!model || !Number.isSafeInteger(remainingAtStart) || remainingAtStart <= 0 || remainingAtStart > 100000000000000 || !Number.isSafeInteger(baseline)) return;
    const previous = budgets[model];
    budgets[model] = { remainingAtStart, baseline, setAt: new Date().toISOString() };
    if (!storeBudgets()) {
      if (previous) budgets[model] = previous; else delete budgets[model];
      $('budgetError').textContent = 'Браузер запретил локальное сохранение. Ориентир не сохранён.'; $('budgetError').hidden = false; return;
    }
    renderEstimates(); $('budgetDialog').close();
  });
  $('refresh').addEventListener('click', () => refresh(true));
  $('period').addEventListener('change', () => refresh());
  $('statsRange').addEventListener('change', renderStats);
  $('addBudget').addEventListener('click', openBudget);
  ['cancelDialog', 'closeDialog'].forEach(id => $(id).addEventListener('click', () => $('budgetDialog').close()));
  setInterval(() => { if ($('autoRefresh').checked && !document.hidden && document.body.dataset.loading !== 'true' && !$('budgetDialog').open) refresh(); }, REFRESH_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && $('autoRefresh').checked && lastSuccess && Date.now() - lastSuccess > REFRESH_MS && document.body.dataset.loading !== 'true') refresh(); });
  // Обратный отсчёт идёт сам, без запросов к провайдерам.
  setInterval(() => { if (!document.hidden && providers.some(provider => provider.quota)) renderProviders(); }, 30000);
  refresh();
})();
