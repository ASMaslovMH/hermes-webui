/* Pure adapters: no credentials, network access, or inferred provider capacity. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.LlmTokensCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const isoDate = value => typeof value === 'string' && Number.isFinite(Date.parse(value)) ? new Date(value).toISOString() : null;
  const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
  const amount = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
  function normalizeQuota(payload = {}) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) payload = {};
    const limits = payload.account_limits || {};
    const pool = limits.pool || {};
    const total = count(pool.total_credentials);
    const authStatus = ['invalid_key', 'no_key'].includes(payload.status);
    let exhausted = payload.provider === 'openai-codex' && !authStatus && total > 0 &&
      count(pool.available_credentials) === 0 && count(pool.exhausted_credentials) === total &&
      count(pool.failed_credentials) === 0;
    const credentials = Array.isArray(pool.credentials) ? pool.credentials : [];
    const retries = credentials.map(row => row && row.status === 'exhausted' ? isoDate(row.retry_after) : null);
    let retryAt = exhausted && credentials.length === total && retries.every(Boolean) ? retries.sort()[0] : null;
    const percent = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100;
    const failed = authStatus || payload.ok === false || payload.status === 'error' || payload.status === 'unavailable' || limits.available === false;
    const windows = failed ? [] : (Array.isArray(limits.windows) ? limits.windows : []).flatMap(window => {
      if (!window || typeof window !== 'object') return [];
      const remaining = percent(window.remaining_percent) ? window.remaining_percent :
        (percent(window.used_percent) ? 100 - window.used_percent : null);
      if (remaining === null) return [];
      const label = String(window.label || 'Лимит');
      // The installed native serializer drops scope, but preserves these labels.
      const model = payload.provider === 'anthropic' ? ({ 'Opus week': 'Opus', 'Sonnet week': 'Sonnet' }[label] || null) : null;
      const models = Array.isArray(window.models) ? [...new Set(window.models.filter(name => typeof name === 'string').map(name => name.trim()).filter(Boolean))] : [];
      return [{
        label, remaining, used: 100 - remaining, scope: model ? 'model' : 'account', model,
        resetAt: typeof window.reset_at === 'string' && Number.isFinite(Date.parse(window.reset_at)) ? window.reset_at : null,
        duration: typeof window.limit_window_seconds === 'number' && window.limit_window_seconds > 0 ? window.limit_window_seconds : null,
        ...(models.length ? { models } : {})
      }];
    });
    const blocking = windows.filter(window => window.remaining === 0 && window.scope === 'account');
    let topLevelBlockingReset = null;
    if (!failed && ['openai-codex', 'anthropic'].includes(payload.provider) && !(total > 1) && blocking.length) {
      exhausted = true;
      topLevelBlockingReset = blocking.every(window => window.resetAt) ? blocking.map(window => isoDate(window.resetAt)).sort().at(-1) : null;
      retryAt = topLevelBlockingReset;
    }
    if (payload.provider === 'openai-codex' && !authStatus && total > 0 && credentials.length === total && count(pool.failed_credentials) === 0) {
      const accountStates = credentials.map(row => {
        if (!row || !['available', 'exhausted'].includes(row.status)) return { blocked: false, retry: null };
        const blockedWindows = (Array.isArray(row.windows) ? row.windows : []).filter(window => window &&
          (window.remaining_percent === 0 || window.used_percent === 100));
        const resets = blockedWindows.map(window => isoDate(window.reset_at));
        const explicitRetry = isoDate(row.retry_after);
        const knownReset = resets.length && resets.every(Boolean) ? resets.sort().at(-1) : null;
        return { blocked: row.status === 'exhausted' || blockedWindows.length > 0,
          retry: explicitRetry ? [explicitRetry, ...resets.filter(Boolean)].sort().at(-1) : knownReset };
      });
      if (accountStates.every(row => row.blocked)) {
        exhausted = true;
        const perCredential = accountStates.every(row => row.retry) ? accountStates.map(row => row.retry).sort()[0] : null;
        const candidates = [topLevelBlockingReset, perCredential].filter(Boolean);
        retryAt = candidates.length ? candidates.sort().at(-1) : null;
      }
    }
    const money = payload.provider === 'openrouter' && !failed && payload.quota;
    const credits = money && typeof money === 'object' && !Array.isArray(money) ? {
      currency: 'USD', remaining: amount(money.limit_remaining), limit: amount(money.limit), used: amount(money.usage),
      uncapped: money.limit === null
    } : null;
    const moneyKnown = credits && [credits.remaining, credits.limit, credits.used].some(value => value !== null);
    return {
      provider: String(payload.provider || ''),
      plan: typeof limits.plan === 'string' ? limits.plan : null,
      source: typeof limits.source === 'string' ? limits.source : null,
      fetchedAt: isoDate(limits.fetched_at),
      state: exhausted || (credits && credits.remaining === 0) ? 'exhausted' : failed && payload.status !== 'unsupported' ? 'error' : (windows.length || moneyKnown ? 'live' : 'unknown'),
      known: exhausted || windows.length > 0 || Boolean(moneyKnown),
      retryAt,
      credits,
      errorKind: ['invalid_key', 'no_key'].includes(payload.status) ? 'auth' : failed ? 'unavailable' : null,
      accounts: limits.pool && Number.isInteger(limits.pool.total_credentials) ? limits.pool.total_credentials : null,
      windows
    };
  }
  // The DirectSDK model-provider plugin drives the Claude Code subscription login. In the default
  // profile that is the login the native OAuth usage route reports on, but the WebUI has no quota
  // route for the plugin id (it answers "unsupported"), so a separate plugin card could never show
  // a remainder. With `sharedClaudeLogin` the plugin and `anthropic` are one Claude subscription
  // card read through `anthropic`. Other profiles may point the plugin at their own Claude config
  // directory, so there the plugin keeps its own card and no quota is borrowed.
  const claudeSubscriptionPlugin = id => /^claude-subscription-directsdk(-experimental)?$/.test(id);
  const antigravitySubscriptionPlugin = id => /^antigravity-subscription-directsdk(-experimental)?$/.test(id);
  function connectedProviders(payload = {}, confirmedQuotas = {}, options = {}) {
    const sharedLogin = Boolean(options) && options.sharedClaudeLogin === true;
    const canonical = id => id === 'google' ? 'gemini' : sharedLogin && claudeSubscriptionPlugin(id) ? 'anthropic' : id;
    const rows = new Map();
    for (const provider of Array.isArray(payload.providers) ? payload.providers : []) {
      if (!provider || typeof provider.id !== 'string') continue;
      // Antigravity quota is shown by the single 'antigravity' card (withAntigravity); the plugin card is redundant.
      if (antigravitySubscriptionPlugin(provider.id)) continue;
      const quota = confirmedQuotas[provider.id];
      const claudeCode = provider.id === 'anthropic' && quota && quota.known === true && quota.source === 'oauth_usage_api';
      const subscriptionPlugin = sharedLogin && provider.has_key === true && claudeSubscriptionPlugin(provider.id);
      if (provider.has_key !== true && !claudeCode) continue;
      const id = canonical(provider.id);
      const row = rows.get(id) || {
        id, name: id === 'gemini' ? 'Gemini' : id === 'anthropic' ? 'Claude' : String(provider.display_name || id),
        connection: null, active: canonical(payload.active_provider) === id, models: []
      };
      if (subscriptionPlugin || (claudeCode && provider.has_key !== true)) row.connection = 'claude-code';
      for (const value of Array.isArray(provider.models) ? provider.models : []) {
        const model = typeof value === 'string' ? value : value && (value.id || value.model);
        if (typeof model === 'string' && !row.models.includes(model)) row.models.push(model);
      }
      rows.set(id, row);
    }
    return Array.from(rows.values()).sort((a, b) => Number(b.active) - Number(a.active));
  }
  function estimateTokens(calibration, currentTotal) {
    const valid = value => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
    if (!calibration || !valid(currentTotal) || !valid(calibration.baseline) ||
        !valid(calibration.remainingAtStart) || calibration.remainingAtStart === 0) return { state: 'unknown' };
    if (currentTotal < calibration.baseline) return { state: 'stale' };
    const usedSinceStart = currentTotal - calibration.baseline;
    const remaining = Math.max(0, calibration.remainingAtStart - usedSinceStart);
    return { state: 'estimated', remaining, usedSinceStart, percent: remaining / calibration.remainingAtStart * 100 };
  }
  // Window length in seconds. The Claude OAuth route reports no duration, only a label.
  const LABEL_SECONDS = { 'Current session': 18000, Session: 18000, 'Current week': 604800, Weekly: 604800,
    'Opus week': 604800, 'Sonnet week': 604800, Daily: 86400 };
  function windowSeconds(window) {
    if (!window) return null;
    if (typeof window.duration === 'number' && window.duration > 0) return window.duration;
    return LABEL_SECONDS[window.label] || null;
  }
  // Linear burn-rate projection inside one window. It is a hint, not a provider fact: usage is rarely
  // uniform, so it is only produced after enough of the window has elapsed to mean anything.
  function paceForecast(window, now = Date.now()) {
    const seconds = windowSeconds(window), resetMs = Date.parse(window && window.resetAt);
    if (!seconds || !Number.isFinite(resetMs) || resetMs <= now) return { state: 'unknown' };
    const total = seconds * 1000, elapsed = total - (resetMs - now);
    if (elapsed <= 0 || elapsed > total) return { state: 'unknown' };
    const used = window.used;
    if (!(used >= 0)) return { state: 'unknown' };
    if (window.remaining <= 0) return { state: 'exhausted' };
    if (elapsed / total < 0.1 || used < 3) return { state: 'early', used, elapsedShare: elapsed / total };
    const rate = used / elapsed;
    const exhaustMs = now + window.remaining / rate;
    return exhaustMs < resetMs
      ? { state: 'tight', exhaustAt: new Date(exhaustMs).toISOString(), used, elapsedShare: elapsed / total }
      : { state: 'ok', used, elapsedShare: elapsed / total, projectedUsed: Math.min(100, rate * total) };
  }
  // One flat list of every known reset moment, soonest first; windows without a reset time go last.
  const fetchedMs = (quota, now) => { const t = Date.parse(quota && quota.fetchedAt); return Number.isFinite(t) && t <= now ? t : now; };
  function resetTimeline(providers, now = Date.now()) {
    const rows = [];
    for (const provider of Array.isArray(providers) ? providers : []) {
      const quota = provider && provider.quota;
      if (!quota || !quota.known) continue;
      if (quota.windows.length) {
        for (const window of quota.windows) {
          const resetMs = Date.parse(window.resetAt);
          rows.push({ providerId: provider.id, provider: provider.name, window, label: window.label,
            remaining: window.remaining, resetAt: Number.isFinite(resetMs) ? new Date(resetMs).toISOString() : null,
            msLeft: Number.isFinite(resetMs) ? resetMs - now : null, seconds: windowSeconds(window),
            blocked: window.remaining === 0 && window.scope === 'account', pace: paceForecast(window, fetchedMs(quota, now)) });
        }
      } else if (quota.state === 'exhausted' && !quota.credits) {
        const retryMs = Date.parse(quota.retryAt);
        rows.push({ providerId: provider.id, provider: provider.name, window: null, label: 'Лимит',
          remaining: 0, resetAt: Number.isFinite(retryMs) ? new Date(retryMs).toISOString() : null,
          msLeft: Number.isFinite(retryMs) ? retryMs - now : null, seconds: null, blocked: true, pace: { state: 'exhausted' } });
      }
    }
    return rows.sort((a, b) => (a.msLeft === null) - (b.msLeft === null) || (a.msLeft - b.msLeft) || a.provider.localeCompare(b.provider));
  }
  function withAntigravity(providers) {
    const list = Array.isArray(providers) ? providers.slice() : [];
    if (!list.some(p => p && p.id === 'antigravity')) {
      list.push({ id: 'antigravity', name: 'Antigravity', connection: 'agy-cli', active: false, models: [] });
    }
    return list;
  }

  return { normalizeQuota, connectedProviders, withAntigravity, estimateTokens, windowSeconds, paceForecast, resetTimeline };
});
