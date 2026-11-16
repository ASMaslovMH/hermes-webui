"""Shared read cursors: real HTTP, isolated homes, no transcript mutations."""
from __future__ import annotations

import collections
import http.client
import json
import threading

import pytest

from api import auth, config, models, profiles, routes


@pytest.fixture
def read_state_http(tmp_path, monkeypatch):
    import server

    state = tmp_path / "webui"
    directory = state / "sessions"
    directory.mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    (home / "profiles" / "work").mkdir(parents=True)
    cache = collections.OrderedDict()
    for module in (config, models, routes):
        if hasattr(module, "STATE_DIR"):
            monkeypatch.setattr(module, "STATE_DIR", state)
        monkeypatch.setattr(module, "SESSION_DIR", directory)
        monkeypatch.setattr(module, "SESSIONS", cache)
        if hasattr(module, "SESSION_INDEX_FILE"):
            monkeypatch.setattr(module, "SESSION_INDEX_FILE", directory / "_index.json")
    monkeypatch.setattr(profiles, "_DEFAULT_HERMES_HOME", home)
    monkeypatch.setattr(profiles, "_active_profile", "default")
    monkeypatch.setattr(profiles, "_is_isolated_profile_mode", lambda: False)
    monkeypatch.setattr(profiles, "_root_profile_names_snapshot", lambda: frozenset({"default"}))
    monkeypatch.setenv("HERMES_WEBUI_PASSWORD", "synthetic-read-state-password")
    monkeypatch.setenv("HERMES_WEBUI_DISABLE_AUTH", "0")
    auth._invalidate_password_hash_cache()
    httpd = server.QuietHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def request(method="GET", payload=None, *, profile="default", authenticated=True,
                csrf_enabled=True, path="/api/sessions/read-state"):
        connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        headers = {"Content-Type": "application/json", "Connection": "close",
                   "Origin": f"http://127.0.0.1:{httpd.server_port}"}
        if authenticated:
            from api.helpers import get_profile_cookie_name

            signed_profile = auth.sign_profile_cookie_value(profile, cookie.split("=", 1)[1])
            headers["Cookie"] = cookie + "; " + get_profile_cookie_name() + "=" + signed_profile
            if csrf_enabled:
                headers[auth.CSRF_HEADER_NAME] = csrf
        try:
            connection.request(method, path, None if payload is None else json.dumps(payload), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read()), response.getheaders()
        finally:
            connection.close()

    status, _, headers = request("POST", {"password": "synthetic-read-state-password"},
                                 authenticated=False, path="/api/auth/login")
    assert status == 200
    cookie = next(value.split(";", 1)[0] for name, value in headers
                  if name.lower() == "set-cookie" and value.startswith(auth._resolve_cookie_name() + "="))
    csrf = auth.csrf_token_for_session(cookie.split("=", 1)[1])
    assert csrf
    try:
        yield request, directory, home, state, cache
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        auth._invalidate_password_hash_cache()


def sidecar(directory, sid="chat", *, profile="default", count=4, generation=0, timestamp=20):
    data = {"session_id": sid, "profile": profile, "message_count": count,
            "transcript_generation": generation, "created_at": 1, "updated_at": timestamp,
            "messages": [{"role": "user" if i % 2 == 0 else "assistant",
                          "content": f"message {i}", "timestamp": timestamp}
                         for i in range(count)]}
    path = directory / f"{sid}.json"
    path.write_text(json.dumps(data))
    return path


def record(sid="chat", count=4, generation=0, timestamp=20):
    return {"session_id": sid, "message_count": count,
            "transcript_generation": generation, "last_message_at": timestamp}


def test_get_starts_with_empty_profile_map(read_state_http):
    request, _, _, _, _ = read_state_http
    status, body, _ = request()
    assert (status, body) == (200, {"profile": "default", "read_states": {}})


def test_profile_claim_mismatch_is_rejected_before_read(read_state_http):
    request, _, _, _, _ = read_state_http
    assert request(profile="work", path="/api/sessions/read-state?profile=default")[0] == 409


def test_post_persists_cursor_across_independent_requests_without_touching_session(read_state_http):
    request, directory, _, _, cache = read_state_http
    path = sidecar(directory)
    before = path.read_bytes()
    expected = {"profile": "default", "read_states": {"chat": {
        "message_count": 4, "transcript_generation": 0, "last_message_at": 20}}}
    status, body, _ = request("POST", {"profile": "default", "records": [record()]})
    assert (status, body) == (200, expected)
    assert request(path="/api/sessions/read-state?profile=default")[:2] == (200, expected)
    assert path.read_bytes() == before
    assert not path.with_suffix(".json.bak").exists()
    assert not cache


def test_post_claim_mismatch_rejects_entire_batch_before_write(read_state_http):
    request, directory, _, _, _ = read_state_http
    sidecar(directory, profile="work")
    status, _, _ = request("POST", {"profile": "default", "records": [record()]}, profile="work")
    assert status == 409
    assert request(profile="work")[1]["read_states"] == {}


def test_malformed_profile_claims_fail_closed(read_state_http):
    request, directory, _, _, _ = read_state_http
    sidecar(directory)
    for claim in (None, "", " default ", "../work", {}, [], 1, False):
        assert request("POST", {"profile": claim, "records": [record()]})[0] == 400
    for query in ("profile=", "profile=..%2Fwork", "profile=default&profile=work"):
        assert request(path="/api/sessions/read-state?" + query)[0] == 400
    assert request()[1]["read_states"] == {}


def test_invalid_batches_fail_closed_atomically_without_transcript_repairs(read_state_http):
    request, directory, _, _, cache = read_state_http
    own = sidecar(directory)
    foreign = sidecar(directory, "foreign", profile="work")
    damaged = directory / "damaged.json"
    damaged.write_text('{"session_id":"different","profile":"default","messages":[]}')
    before = {p: p.read_bytes() for p in (own, foreign, damaged)}
    bad_records = [
        ({}, 400), ({"records": None}, 400), ({"records": {}}, 400),
        ({"records": [record()] * 201}, 400), ({"records": [None]}, 400),
        ({"records": [record(), record(sid="../escape")]}, 400),
        ({"records": [record(), {"session_id": "chat"}]}, 400),
    ]
    for field in ("message_count", "transcript_generation", "last_message_at"):
        for value in (-1, True, "2", None, float("nan"), float("inf")):
            bad_records.append(({"records": [record(), {**record(), field: value}]}, 400))
    for field in ("message_count", "transcript_generation"):
        bad_records.append(({"records": [record(), {**record(), field: 1.5}]}, 400))
    for sid, status in (("missing", 404), ("foreign", 409), ("damaged", 404)):
        bad_records.append(({"records": [record(), record(sid=sid)]}, status))
    for extra in ({"message_count": 5}, {"transcript_generation": 1}, {"last_message_at": 21}):
        bad_records.append(({"records": [record(), {**record(), **extra}]}, 409))
    results = []
    for payload, expected in bad_records:
        status, _, _ = request("POST", payload)
        saved = request()[1].get("read_states")
        results.append((status == expected and saved == {}, payload, status, saved))
    assert all(row[0] for row in results), [row[1:] for row in results if not row[0]]
    assert {p: p.read_bytes() for p in before} == before
    assert not list(directory.glob("*.bak"))
    assert not cache


def test_cursor_is_monotone_and_stale_batches_cannot_regress_it(read_state_http):
    request, directory, _, _, _ = read_state_http
    sidecar(directory, count=6, generation=2, timestamp=40)
    ranks = [record(count=4, generation=1, timestamp=20), record(count=3, generation=1, timestamp=10),
             record(count=2, generation=2, timestamp=30), record(count=5, generation=2, timestamp=30),
             record(count=5, generation=2, timestamp=35), record(count=6, generation=1, timestamp=40)]
    expected = [ranks[0], ranks[0], ranks[2], ranks[3], ranks[4], ranks[4]]
    for sent, kept in zip(ranks, expected):
        status, body, _ = request("POST", {"profile": "default", "records": [sent]})
        assert status == 200
        assert body["read_states"]["chat"] == {
            "message_count": kept["message_count"], "transcript_generation": kept["transcript_generation"],
            "last_message_at": kept["last_message_at"]}


def test_auth_negative_controls_do_not_read_or_write(read_state_http):
    request, directory, _, state, _ = read_state_http
    sidecar(directory)
    assert request(authenticated=False)[0] == 401
    assert request("POST", {"profile": "default", "records": [record()]}, authenticated=False)[0] == 401
    assert request("POST", {"profile": "default", "records": [record()]}, csrf_enabled=False)[0] in (401, 403)
    assert not (state / "session_read_state.sqlite3").exists()
    assert request()[1]["read_states"] == {}


def test_profiles_are_isolated_and_foreign_sessions_cannot_be_marked(read_state_http):
    request, directory, _, _, _ = read_state_http
    sidecar(directory)
    sidecar(directory, "work-chat", profile="work", count=2, timestamp=30)
    assert request("POST", {"profile": "default", "records": [record()]})[0] == 200
    work_record = record("work-chat", 2, 0, 30)
    assert request("POST", {"profile": "work", "records": [record()]}, profile="work")[0] == 409
    assert request("POST", {"profile": "work", "records": [work_record]}, profile="work")[0] == 200
    assert set(request()[1]["read_states"]) == {"chat"}
    assert set(request(profile="work")[1]["read_states"]) == {"work-chat"}


def test_state_db_only_sessions_validate_against_visible_counts(read_state_http, monkeypatch):
    request, _, _, _, _ = read_state_http
    monkeypatch.setattr(models, "get_state_db_session_summary",
                        lambda sid, **_: {"message_count": 3, "last_message_at": 12.0})
    assert request("POST", {"profile": "default", "records": [record("agent", 4, 0, 12)]})[0] == 409
    assert request("POST", {"profile": "default", "records": [record("agent", 3, 0, 12)]})[0] == 200


def test_changed_write_publishes_scoped_event_and_noop_does_not(read_state_http):
    from api import session_events

    request, directory, _, _, _ = read_state_http
    sidecar(directory)
    seen = []
    listener = seen.append
    session_events._SESSION_LIST_CHANGED_LISTENERS.add(listener)
    try:
        assert request("POST", {"profile": "default", "records": [record()]})[0] == 200
        assert request("POST", {"profile": "default", "records": [record()]})[0] == 200
    finally:
        session_events._SESSION_LIST_CHANGED_LISTENERS.discard(listener)
    assert seen == ["default"]


def test_concurrent_writers_and_reopened_database_keep_highest_cursor(read_state_http):
    request, directory, _, state, _ = read_state_http
    sidecar(directory, count=12, timestamp=50)
    results = []

    def write(count):
        results.append(request("POST", {"profile": "default", "records": [record(count=count, timestamp=count)]})[0])

    threads = [threading.Thread(target=write, args=(count,)) for count in range(1, 13)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [200] * 12
    assert request()[1]["read_states"]["chat"]["message_count"] == 12
    import sqlite3
    with sqlite3.connect(state / "session_read_state.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_read_state").fetchone() == (1,)
