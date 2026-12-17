"""Tests for api/antigravity_quota.py and providers.get_provider_quota("antigravity").

No network, no real agy: subprocess is always faked.
"""
import json
import os
import subprocess
import sys
import threading
import time
import types
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import api.antigravity_quota as aq

SAMPLE = r'''{"conversation_id":"","status":"SUCCESS","response":"Gemini Models\tWeekly Limit Remaining\t100%\t2026-12-08T17:18:25Z\n","duration_seconds":0,"num_turns":0,"command":{"name":"usage","data":{"groups":[{"name":"Gemini Models","description":"x","buckets":[{"id":"gemini-weekly","name":"Weekly Limit Remaining","window":"weekly","remaining_fraction":0.9989170432090759,"reset_time":"2026-12-08T17:18:25Z"},{"id":"gemini-5h","name":"Five Hour Limit Remaining","window":"5h","remaining_fraction":1,"reset_time":"2026-12-02T11:09:27Z"}]}]}}}'''

FETCHED = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
AGY_BIN = Path("/nonexistent/agy")
EXPECTED_KEYS = {
    "provider", "source", "title", "plan", "windows", "details",
    "available", "unavailable_reason", "fetched_at",
}


@pytest.fixture(autouse=True)
def _fresh_cache():
    aq.reset_cache()
    yield
    aq.reset_cache()


def _bucket(window="5h", fraction=0.5, reset="2026-12-02T11:09:27Z", **extra):
    b = {"id": "b", "name": "n", "window": window,
         "remaining_fraction": fraction, "reset_time": reset}
    b.update(extra)
    return b


def _payload(groups):
    return json.dumps({
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": groups}},
    })


def _group(name, buckets):
    return {"name": name, "buckets": buckets}


def _assert_unavailable(res, reason):
    assert res["available"] is False
    assert res["windows"] == []
    assert res["details"] == []
    assert res["plan"] is None
    assert res["unavailable_reason"] == reason


class FakeRun:
    def __init__(self, stdout=SAMPLE, returncode=0, stderr="", raises=None, sleep=0.0):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.raises = raises
        self.sleep = sleep
        self.calls = []
        self.lock = threading.Lock()
        self.cwd_state = []

    def __call__(self, argv, **kwargs):
        with self.lock:
            self.calls.append((list(argv), kwargs))
        cwd = kwargs.get("cwd")
        if cwd is not None:
            self.cwd_state.append(
                (os.path.isdir(cwd), os.listdir(cwd) if os.path.isdir(cwd) else None)
            )
        if self.sleep:
            time.sleep(self.sleep)
        if self.raises is not None:
            raise self.raises
        return types.SimpleNamespace(
            returncode=self.returncode, stdout=self.stdout, stderr=self.stderr
        )


# 1
def test_parse_usage_sample():
    res = aq.parse_usage(SAMPLE, fetched_at=FETCHED)
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["provider"] == "antigravity"
    assert res["source"] == "agy_cli_usage"
    assert res["title"] == "Antigravity"
    assert res["plan"] is None
    assert res["details"] == []
    assert res["available"] is True
    assert res["unavailable_reason"] is None
    assert res["fetched_at"] == "2026-12-02T03:00:00Z"
    assert len(res["windows"]) == 2
    assert res["windows"][0] == {
        "label": "Gemini · 5 часов",
        "used_percent": 0.0,
        "remaining_percent": 100.0,
        "reset_at": "2026-12-02T11:09:27Z",
        "detail": None,
        "limit_window_seconds": 18000,
    }
    w = res["windows"][1]
    assert w["label"] == "Gemini · Неделя"
    assert w["remaining_percent"] == 99.89
    assert w["used_percent"] == 0.11
    assert w["reset_at"] == "2026-12-08T17:18:25Z"
    assert w["limit_window_seconds"] == 604800
    assert w["detail"] is None


# 2
def test_label_short_name_rules():
    res = aq.parse_usage(_payload([_group("Claude", [_bucket("5h")])]), fetched_at=FETCHED)
    assert [w["label"] for w in res["windows"]] == ["Claude · 5 часов"]
    res = aq.parse_usage(_payload([_group(" Models", [_bucket("5h")])]), fetched_at=FETCHED)
    assert [w["label"] for w in res["windows"]] == ["Models · 5 часов"]


# 3
def test_group_order_and_window_order():
    groups = [
        _group("Zeta Models", [_bucket("weekly"), _bucket("5h")]),
        _group("Alpha Models", [_bucket("weekly"), _bucket("5h")]),
    ]
    res = aq.parse_usage(_payload(groups), fetched_at=FETCHED)
    assert [w["label"] for w in res["windows"]] == [
        "Zeta · 5 часов", "Zeta · Неделя", "Alpha · 5 часов", "Alpha · Неделя",
    ]


# 4
def test_invalid_buckets_and_groups_skipped():
    bad = [
        _bucket("daily"),
        _bucket("5h", True),
        _bucket("5h", -0.1),
        _bucket("5h", 1.5),
        _bucket("5h", "0.5"),
        _bucket("5h", 0.5, 12345),
        _bucket("5h", 0.5, "not-a-date"),
        "not a dict",
        42,
        None,
    ]
    good = _bucket("weekly", 0.25, "2026-12-08T17:18:25Z")
    groups = [
        _group("Bad Models", bad),
        {"buckets": [_bucket("5h")]},
        _group("", [_bucket("5h")]),
        _group("Good Models", bad + [good]),
    ]
    res = aq.parse_usage(_payload(groups), fetched_at=FETCHED)
    assert res["available"] is True
    assert [w["label"] for w in res["windows"]] == ["Good · Неделя"]
    assert res["windows"][0]["remaining_percent"] == 25.0
    assert res["windows"][0]["used_percent"] == 75.0


def test_fraction_boundaries_and_int_accepted():
    res = aq.parse_usage(
        _payload([_group("G", [_bucket("5h", 0), _bucket("weekly", 1)])]),
        fetched_at=FETCHED,
    )
    assert [w["remaining_percent"] for w in res["windows"]] == [0.0, 100.0]
    assert [w["used_percent"] for w in res["windows"]] == [100.0, 0.0]


def test_reset_time_timezone_handling():
    res = aq.parse_usage(
        _payload([_group("G", [
            _bucket("5h", 0.5, "2026-12-08T17:18:25"),
            _bucket("weekly", 0.5, "2026-12-08T17:18:25+07:00"),
        ])]),
        fetched_at=FETCHED,
    )
    assert [w["reset_at"] for w in res["windows"]] == [
        "2026-12-08T17:18:25Z", "2026-12-08T10:18:25Z",
    ]


# 5
@pytest.mark.parametrize("text", [
    "not json",
    "[]",
    '{"status":"ERROR"}',
    '{"status":"SUCCESS"}',
    '{"status":"SUCCESS","command":{}}',
    '{"status":"SUCCESS","command":{"data":{}}}',
    '{"status":"SUCCESS","command":{"data":{"groups":{}}}}',
    '{"status":"SUCCESS","command":{"data":{"groups":"x"}}}',
    '{"status":"ERROR","command":{"data":{"groups":[]}}}',
])
def test_invalid_output_is_unavailable(text):
    res = aq.parse_usage(text, fetched_at=FETCHED)
    assert set(res.keys()) == EXPECTED_KEYS
    _assert_unavailable(res, "invalid_agy_output")


def test_no_valid_buckets_reason():
    for text in (
        _payload([]),
        _payload([_group("G", [])]),
        _payload([_group("G", [_bucket("daily")])]),
    ):
        res = aq.parse_usage(text, fetched_at=FETCHED)
        _assert_unavailable(res, "no_usage_windows")


# 6
def test_fetch_runs_agy_with_expected_arguments():
    fake = FakeRun()
    ts = 1764644400.0
    res = aq.fetch_account_limits(run=fake, now=lambda: ts, agy_bin=AGY_BIN)
    assert len(fake.calls) == 1
    argv, kw = fake.calls[0]
    assert argv == [
        str(AGY_BIN), "-p", "/usage", "--print-timeout", "30s",
        "--output-format", "json",
    ]
    assert kw["capture_output"] is True
    assert kw["text"] is True
    assert kw["timeout"] == 45
    assert kw["check"] is False
    assert kw["stdin"] == subprocess.DEVNULL
    assert isinstance(kw["env"], dict)
    for key in ("PATH", "HOME"):
        if key in os.environ:
            assert kw["env"][key] == os.environ[key]
    cwd = kw["cwd"]
    assert isinstance(cwd, (str, Path))
    assert fake.cwd_state == [(True, [])]
    assert not os.path.exists(cwd)
    assert res["available"] is True
    assert len(res["windows"]) == 2
    expected = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert res["fetched_at"] == expected


def test_cwd_removed_even_when_run_fails():
    fake = FakeRun(raises=FileNotFoundError("x"))
    aq.fetch_account_limits(run=fake, now=lambda: 1.0, agy_bin=AGY_BIN)
    cwd = fake.calls[0][1]["cwd"]
    assert fake.cwd_state == [(True, [])]
    assert not os.path.exists(cwd)


# 7
def test_cache_window():
    fake = FakeRun()
    first = aq.fetch_account_limits(run=fake, now=lambda: 1000.0, agy_bin=AGY_BIN)
    second = aq.fetch_account_limits(run=fake, now=lambda: 1059.0, agy_bin=AGY_BIN)
    assert len(fake.calls) == 1
    assert second == first
    aq.fetch_account_limits(run=fake, now=lambda: 1060.0, agy_bin=AGY_BIN)
    assert len(fake.calls) == 2


def test_refresh_bypasses_cache_and_stores_result():
    fake = FakeRun()
    aq.fetch_account_limits(run=fake, now=lambda: 1000.0, agy_bin=AGY_BIN)
    aq.fetch_account_limits(refresh=True, run=fake, now=lambda: 1001.0, agy_bin=AGY_BIN)
    assert len(fake.calls) == 2
    aq.fetch_account_limits(run=fake, now=lambda: 1002.0, agy_bin=AGY_BIN)
    assert len(fake.calls) == 2
    # cache age is measured from the refreshed fetch (1001), so 1061 expires it
    aq.fetch_account_limits(run=fake, now=lambda: 1061.0, agy_bin=AGY_BIN)
    assert len(fake.calls) == 3


# 8
def test_errors_not_cached():
    bad = FakeRun(raises=FileNotFoundError("secret-path-XYZ"))
    res = aq.fetch_account_limits(run=bad, now=lambda: 1000.0, agy_bin=AGY_BIN)
    _assert_unavailable(res, "agy_not_installed")
    good = FakeRun()
    res = aq.fetch_account_limits(run=good, now=lambda: 1001.0, agy_bin=AGY_BIN)
    assert len(good.calls) == 1
    assert res["available"] is True


@pytest.mark.parametrize("fake_kwargs, reason", [
    ({"raises": FileNotFoundError("secret-path-XYZ /nonexistent/agy")}, "agy_not_installed"),
    ({"raises": PermissionError("secret-path-XYZ /nonexistent/agy")}, "agy_not_installed"),
    ({"raises": subprocess.TimeoutExpired(cmd="x", timeout=45)}, "agy_timeout"),
    ({"returncode": 3, "stderr": "stderr-secret-XYZ", "stdout": "garbage"}, "agy_exit_3"),
    ({"returncode": 1, "stderr": "stderr-secret-XYZ", "stdout": "garbage"}, "agy_exit_1"),
    ({"returncode": 0, "stdout": "garbage", "stderr": "stderr-secret-XYZ"}, "invalid_agy_output"),
])
def test_failure_reasons_and_no_leaks(fake_kwargs, reason):
    fake = FakeRun(**fake_kwargs)
    res = aq.fetch_account_limits(run=fake, now=lambda: 1000.0, agy_bin=AGY_BIN)
    _assert_unavailable(res, reason)
    text = repr(res)
    assert "garbage" not in text
    assert "stderr-secret-XYZ" not in text
    assert "secret-path-XYZ" not in text
    assert "/nonexistent" not in text


# 9
def test_concurrent_callers_single_run():
    fake = FakeRun(sleep=0.2)
    results = []
    rlock = threading.Lock()
    barrier = threading.Barrier(6)

    def worker():
        barrier.wait()
        r = aq.fetch_account_limits(run=fake, now=lambda: 1000.0, agy_bin=AGY_BIN)
        with rlock:
            results.append(r)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(results) == 6
    assert len(fake.calls) == 1
    assert all(r == results[0] for r in results)
    assert results[0]["available"] is True


# 10
def test_providers_antigravity_available(monkeypatch):
    import api.providers as providers
    limits = aq.parse_usage(SAMPLE, fetched_at=FETCHED)
    seen = []

    def fake(refresh=False):
        seen.append(refresh)
        return limits

    monkeypatch.setattr(aq, "fetch_account_limits", fake)
    expected = {
        "ok": True,
        "provider": "antigravity",
        "display_name": "Antigravity",
        "supported": True,
        "status": "available",
        "label": "Antigravity",
        "quota": None,
        "account_limits": limits,
        "message": "Antigravity account limits loaded.",
    }
    assert providers.get_provider_quota("antigravity") == expected
    assert seen == [False]
    assert providers.get_provider_quota("antigravity", refresh=True) == expected
    assert seen == [False, True]
    assert providers.get_provider_quota("  Antigravity ") == expected
    assert len(seen) == 3


# 11
def test_providers_antigravity_unavailable(monkeypatch):
    import api.providers as providers
    unavailable = {
        "provider": "antigravity", "source": "agy_cli_usage", "title": "Antigravity",
        "plan": None, "windows": [], "details": [], "available": False,
        "unavailable_reason": "agy_timeout", "fetched_at": "2026-12-02T03:00:00Z",
    }
    monkeypatch.setattr(aq, "fetch_account_limits", lambda refresh=False: unavailable)
    assert providers.get_provider_quota("antigravity") == {
        "ok": False,
        "provider": "antigravity",
        "display_name": "Antigravity",
        "supported": True,
        "status": "unavailable",
        "label": "Antigravity",
        "quota": None,
        "account_limits": unavailable,
        "message": "Antigravity account limits are unavailable. agy_timeout",
    }


# 12
def test_providers_regression():
    import api.providers as providers
    assert providers.get_provider_quota("some-unknown-provider")["status"] == "unsupported"
    assert providers._PROVIDER_DISPLAY["antigravity"] == "Antigravity"
    assert "antigravity" not in providers._ACCOUNT_USAGE_PROVIDERS
