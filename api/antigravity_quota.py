"""Antigravity CLI (`agy`) quota for the LLM-tokens dashboard.

Contract (the only specification both roles are guaranteed to see).

`agy -p /usage --output-format json` prints one JSON document on stdout. Shape (real sample, trimmed)::

    {"status": "SUCCESS", "response": "...tab separated text...", "command": {"name": "usage", "data": {
      "groups": [{"name": "Gemini Models", "buckets": [
        {"id": "gemini-weekly", "name": "Weekly Limit Remaining", "window": "weekly",
         "remaining_fraction": 0.9989170432090759, "reset_time": "2026-12-08T17:18:25Z"},
        {"id": "gemini-5h", "name": "Five Hour Limit Remaining", "window": "5h",
         "remaining_fraction": 1, "reset_time": "2026-12-02T11:09:27Z"}]}]}}}

Constants
---------
AGY_BIN            Path.home() / ".local" / "bin" / "agy"
CACHE_SECONDS      60
RUN_TIMEOUT_SECONDS 45
WINDOW_SECONDS     {"5h": 18000, "weekly": 604800}
WINDOW_LABELS      {"5h": "5 часов", "weekly": "Неделя"}

account_limits dict (always exactly these keys)
-----------------------------------------------
    provider "antigravity", source "agy_cli_usage", title "Antigravity", plan None,
    windows [...], details [], available bool, unavailable_reason str | None, fetched_at "YYYY-MM-DDTHH:MM:SSZ"
Each window: {"label", "used_percent", "remaining_percent", "reset_at", "detail": None, "limit_window_seconds"}.

parse_usage(stdout, *, fetched_at) -> dict          # never raises
    1. `stdout` must be JSON; top level a dict with status == "SUCCESS" and command.data.groups a list.
       Anything else (bad JSON, other status, wrong shape) -> unavailable dict, reason "invalid_agy_output".
    2. For every group (dict with a non-empty str "name") in source order and every bucket (dict) of
       group["buckets"] whose "window" is a key of WINDOW_SECONDS, whose "remaining_fraction" is an int/float
       (bool excluded) with 0 <= value <= 1, and whose "reset_time" is a str parseable as ISO-8601
       (a trailing "Z" means UTC): build a window.
         label = f"{short} · {WINDOW_LABELS[window]}" where short = name without a trailing " Models",
                 stripped (the whole stripped name if that leaves nothing).
         remaining_percent = round(remaining_fraction * 100, 2); used_percent = round(100 - remaining_percent, 2)
         reset_at = the instant in UTC, formatted "YYYY-MM-DDTHH:MM:SSZ" (naive input is taken as UTC)
         limit_window_seconds = WINDOW_SECONDS[window]
       Invalid buckets/groups are skipped silently. Within a group the "5h" window comes before "weekly";
       groups keep source order.
    3. No window built -> unavailable dict, reason "no_usage_windows". Otherwise available True, reason None.
    `fetched_at` is a timezone-aware datetime, formatted like reset_at.
    An unavailable dict has windows [], details [], plan None, available False.

fetch_account_limits(*, refresh=False, run=subprocess.run, now=time.time, agy_bin=AGY_BIN) -> dict   # never raises
    * Runs `run([str(agy_bin), "-p", "/usage", "--print-timeout", "30s", "--output-format", "json"], ...)`
      with keyword arguments capture_output=True, text=True, timeout=RUN_TIMEOUT_SECONDS, check=False,
      stdin=subprocess.DEVNULL, cwd=<fresh empty temporary directory that exists during the call and is removed
      afterwards>, env=<copy of os.environ>.
    * OSError (e.g. FileNotFoundError) -> unavailable, reason "agy_not_installed".
      subprocess.TimeoutExpired -> unavailable, reason "agy_timeout".
      returncode != 0 -> unavailable, reason f"agy_exit_{returncode}".
      Otherwise the result of parse_usage(completed.stdout, fetched_at=<now() as UTC datetime>).
    * Raw stdout/stderr, exception text and paths never appear in the returned dict.
    * Cache: an AVAILABLE result is reused while now() - cached_at < CACHE_SECONDS, without calling `run`.
      refresh=True skips the cache read (and stores a fresh available result). Unavailable results are never cached.
    * Concurrency: one module-level threading.Lock serialises the check-cache-then-run section, so concurrent
      callers trigger a single run when the first one succeeds.

reset_cache() -> None    # drops the cached result (used by tests)
"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

AGY_BIN = Path.home() / ".local" / "bin" / "agy"
CACHE_SECONDS = 60
RUN_TIMEOUT_SECONDS = 45
WINDOW_SECONDS = {"5h": 18000, "weekly": 604800}
WINDOW_LABELS = {"5h": "5 часов", "weekly": "Неделя"}


def parse_usage(stdout: str, *, fetched_at: datetime) -> dict[str, Any]:
    raise NotImplementedError


def fetch_account_limits(
    *,
    refresh: bool = False,
    run: Callable[..., Any] = subprocess.run,
    now: Callable[[], float] = time.time,
    agy_bin: Path = AGY_BIN,
) -> dict[str, Any]:
    raise NotImplementedError


def reset_cache() -> None:
    raise NotImplementedError
