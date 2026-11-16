"""Profile-scoped shared read cursors, never stored in session transcripts.

The cursor is WebUI-owned UI state.  It lives in its own SQLite file under the
WebUI state directory, keyed by the exact resolved profile home, so it never
touches the Agent ``state.db`` or a session sidecar.
"""
from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing

from api import config, profiles
from api.agent_sessions import open_state_db_readonly
from api.workspace import _resolve_profile_home_param

MAX_RECORDS = 200
_FIELDS = ("message_count", "transcript_generation", "last_message_at")
_MISSING = object()


class ReadStateError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── request identity ────────────────────────────────────────────────────────
def _request_profile(claim=_MISSING) -> str:
    profile = profiles.get_active_profile_name()
    if not isinstance(profile, str) or not profiles._PROFILE_ID_RE.fullmatch(profile):
        raise ReadStateError("Invalid request profile")
    if claim is not _MISSING:
        if not isinstance(claim, str) or not profiles._PROFILE_ID_RE.fullmatch(claim):
            raise ReadStateError("Invalid read-state profile claim")
        if not profiles._profiles_match(claim, profile):
            raise ReadStateError("Read-state profile does not match request profile", 409)
    return profile


def _scope() -> str:
    try:
        return str(_resolve_profile_home_param(profiles.get_active_profile_name()).resolve(strict=False))
    except (OSError, ValueError):
        raise ReadStateError("Unverifiable request profile") from None


def _path():
    return config.STATE_DIR / "session_read_state.sqlite3"


# ── storage ─────────────────────────────────────────────────────────────────
def _read(connection, scope: str) -> dict:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_read_state'"
    ).fetchone()
    if not exists:
        return {}
    return {sid: {"message_count": count, "transcript_generation": generation,
                  "last_message_at": timestamp}
            for sid, count, generation, timestamp in connection.execute(
                "SELECT session_id, message_count, transcript_generation, last_message_at "
                "FROM session_read_state WHERE profile_home = ?", (scope,))}


def get_read_states() -> dict:
    """Read a fresh snapshot; no process-local cache can hide peer writes."""
    scope = _scope()
    path = _path()
    if not path.exists():
        return {}
    with closing(open_state_db_readonly(path)) as connection:
        return _read(connection, scope)


def _rank(row) -> tuple:
    return (row["transcript_generation"], row["message_count"], row["last_message_at"])


def update_read_states(records: list) -> tuple[dict, bool]:
    """Merge a validated batch monotonically; return (profile map, changed)."""
    scope = _scope()
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    changed = False
    with closing(sqlite3.connect(path, timeout=15, isolation_level=None)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS session_read_state ("
                "profile_home TEXT NOT NULL, session_id TEXT NOT NULL, "
                "message_count INTEGER NOT NULL, transcript_generation INTEGER NOT NULL, "
                "last_message_at REAL NOT NULL, PRIMARY KEY (profile_home, session_id))")
            current = _read(connection, scope)
            for row in records:
                previous = current.get(row["session_id"])
                if previous is not None and _rank(row) <= _rank(previous):
                    continue
                connection.execute(
                    "INSERT OR REPLACE INTO session_read_state VALUES (?, ?, ?, ?, ?)",
                    (scope, row["session_id"], row["message_count"],
                     row["transcript_generation"], row["last_message_at"]))
                current[row["session_id"]] = {field: row[field] for field in _FIELDS}
                changed = True
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    return current, changed


# ── validation (read-only; never uses repairing Session.load / cache) ───────
def _valid_number(value, *, integer=False) -> bool:
    if integer:
        return type(value) is int and 0 <= value <= (1 << 63) - 1
    try:
        return type(value) in (int, float) and value >= 0 and math.isfinite(value)
    except OverflowError:
        return False


def _validate_records(records) -> list:
    from api.models import is_safe_session_id

    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise ReadStateError(f"records must be a list of at most {MAX_RECORDS} cursors")
    for row in records:
        if not isinstance(row, dict) or not is_safe_session_id(row.get("session_id")):
            raise ReadStateError("Invalid read-state session_id")
        for field in _FIELDS:
            if not _valid_number(row.get(field), integer=field != "last_message_at"):
                raise ReadStateError(f"Invalid read-state {field}")
    return records


def _sidecar_snapshot(sid: str, profile: str):
    from api import models

    path = models.SESSION_DIR / f"{sid}.json"
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise ReadStateError("Session ownership is unverifiable", 404) from None
    if not isinstance(data, dict) or data.get("session_id") != sid:
        raise ReadStateError("Invalid session identity", 404)
    owner = data.get("profile")
    if owner is not None and (not isinstance(owner, str) or not profiles._PROFILE_ID_RE.fullmatch(owner)):
        raise ReadStateError("Invalid session ownership", 404)
    if not profiles._profiles_match(owner, profile):
        raise ReadStateError("Session belongs to a different profile", 409)
    messages = data.get("messages")
    if not isinstance(messages, list) or any(not isinstance(row, dict) for row in messages):
        raise ReadStateError("Invalid session transcript metadata", 404)
    stamps = [row.get("timestamp", 0) for row in messages]
    stamps.extend((data.get("updated_at", 0), data.get("pending_started_at") or 0))
    generation = data.get("transcript_generation", 0)
    return {"message_count": max(len(messages), 1 if data.get("pending_user_message") else 0),
            "transcript_generation": generation if _valid_number(generation, integer=True) else 0,
            "last_message_at": max((v for v in stamps if _valid_number(v)), default=0)}


def _current_session_cursor(sid: str, profile: str) -> dict:
    from api.models import get_state_db_session_summary

    current = _sidecar_snapshot(sid, profile)
    summary = get_state_db_session_summary(sid)
    state_count = int(summary["message_count"]) if _valid_number(summary.get("message_count"), integer=True) else 0
    state_last = float(summary["last_message_at"]) if _valid_number(summary.get("last_message_at")) else 0.0
    if current is None:
        if state_count <= 0:
            raise ReadStateError("Session not found", 404)
        return {"message_count": state_count, "transcript_generation": 0,
                "last_message_at": state_last}
    current["message_count"] = max(current["message_count"], state_count)
    current["last_message_at"] = max(current["last_message_at"], state_last)
    return current


def _validate_current(records: list, profile: str) -> None:
    for row in records:
        current = _current_session_cursor(row["session_id"], profile)
        if any(row[field] > current[field] for field in _FIELDS):
            raise ReadStateError("Read cursor is ahead of the current session", 409)


# ── route-facing API ────────────────────────────────────────────────────────
def get_read_state_payload(query: dict) -> dict:
    claims = query.get("profile", [])
    if len(claims) > 1:
        raise ReadStateError("Multiple read-state profile claims")
    profile = _request_profile(claims[0] if claims else _MISSING)
    return {"profile": profile, "read_states": get_read_states()}


def update_read_state_payload(body) -> tuple[dict, bool]:
    """Validate everything first; persist nothing unless the whole batch is valid."""
    if not isinstance(body, dict):
        raise ReadStateError("Expected a JSON object")
    profile = _request_profile(body.get("profile", _MISSING))
    records = _validate_records(body.get("records"))
    _validate_current(records, profile)
    states, changed = update_read_states(records)
    return {"profile": profile, "read_states": states}, changed
