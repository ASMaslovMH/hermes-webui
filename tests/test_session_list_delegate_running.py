"""Delegated subagent children have no WebUI stream; state.db is their liveness."""
import sqlite3
import time

import api.route_session_list_cache as cache


def _db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, started_at REAL,"
        " ended_at REAL, last_activity_at REAL)"
    )
    conn.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def test_only_open_recent_subagents_are_running(tmp_path, monkeypatch):
    now = time.time()
    db = tmp_path / "state.db"
    _db(db, [
        ("live", "subagent", now - 900, None, now - 5),
        ("done", "subagent", now - 900, now - 10, now - 10),
        ("crashed", "subagent", now - 90000, None, now - 80000),
        ("parent", "webui", now - 900, None, now - 5),
    ])
    monkeypatch.setattr(cache, "_active_state_db_path", lambda: db)
    ids = ["live", "done", "crashed", "parent", "missing"]
    assert cache._session_list_running_delegate_ids(ids) == {"live"}


def test_overlay_stamps_delegate_running(tmp_path, monkeypatch):
    now = time.time()
    db = tmp_path / "state.db"
    _db(db, [("live", "subagent", now - 60, None, now - 1)])
    monkeypatch.setattr(cache, "_active_state_db_path", lambda: db)
    rows = [
        {"session_id": "live", "raw_source": "subagent"},
        {"session_id": "other", "raw_source": "webui"},
    ]
    out = {r["session_id"]: r for r in cache._session_list_cache_overlay_runtime_rows(rows)}
    assert out["live"]["delegate_running"] is True
    assert out["other"]["delegate_running"] is False
