"""A Gateway run reporting status "unknown" (host reset) must be discarded and the turn settled, never polled forever."""
from collections import OrderedDict
import io
import json
import socket
import threading
import types
import urllib.error
import urllib.request
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import api.gateway_chat as gateway_chat
import api.models as models
import api.streaming as streaming
from api.config import ACTIVE_RUNS, STREAMS, STREAMS_LOCK
from api.models import new_session

UNKNOWN = {"status": "unknown", "admission_id": "adm1", "execution_generation": 3}
HARNESS_CAP = 20


# ---------------------------------------------------------------- helper (H) --

class _Recorder:
    def __init__(self):
        self.requests = []  # dicts: method, path, headers, body
        self.code = 200
        self.redirect_to = None


@pytest.fixture
def server():
    rec = _Recorder()

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            rec.requests.append({"method": self.command, "path": self.path,
                                 "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
            if rec.redirect_to and self.path != rec.redirect_to:
                self.send_response(302)
                self.send_header("Location", rec.redirect_to)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = b'{"ok": true}'
            self.send_response(rec.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_POST = do_GET = do_PUT = do_DELETE = _handle

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    rec.base_url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield rec
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def test_h1_success_posts_exact_contract(server):
    result = gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run_1", dict(UNKNOWN))
    assert result is None
    assert len(server.requests) == 1, f"expected one request, saw {server.requests!r}"
    req = server.requests[0]
    assert req["method"] == "POST"
    assert req["path"] == "/v1/runs/run_1/resolve-unknown"
    assert json.loads(req["body"]) == {"admission_id": "adm1", "execution_generation": 3}
    assert req["headers"].get("authorization") == "Bearer k1"
    assert req["headers"].get("content-type", "").split(";")[0].strip() == "application/json"
    assert req["headers"].get("accept") == "application/json"


def test_h1b_body_has_no_extra_keys_and_values_copied_unchanged(server):
    status = {"status": "unknown", "admission_id": "adm-\u00e9", "execution_generation": 7, "extra": "x", "error": "e"}
    gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run_1", status)
    assert len(server.requests) == 1
    body = json.loads(server.requests[0]["body"])
    assert body == {"admission_id": "adm-\u00e9", "execution_generation": 7}, f"unexpected body {body!r}"


def test_h2_empty_api_key_sends_no_authorization(server):
    gateway_chat._resolve_gateway_unknown_run(server.base_url, "", "run_1", dict(UNKNOWN))
    assert len(server.requests) == 1
    assert "authorization" not in server.requests[0]["headers"], "empty api key must not send Authorization"


def test_h3_trailing_slash_base_url_has_no_double_slash(server):
    gateway_chat._resolve_gateway_unknown_run(server.base_url + "/", "k1", "run_1", dict(UNKNOWN))
    assert len(server.requests) == 1
    assert server.requests[0]["path"] == "/v1/runs/run_1/resolve-unknown"


def test_h4_run_id_is_percent_quoted_fully(server):
    gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run/a b", dict(UNKNOWN))
    assert len(server.requests) == 1
    assert server.requests[0]["path"] == "/v1/runs/run%2Fa%20b/resolve-unknown"


def test_h5_non_2xx_raises_runtime_error_naming_code_without_retry(server):
    server.code = 409
    with pytest.raises(RuntimeError) as info:
        gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run_1", dict(UNKNOWN))
    assert not isinstance(info.value, NotImplementedError), "unimplemented stub is not an error contract"
    assert "409" in str(info.value), f"message must name the HTTP code: {info.value!s}"
    assert len(server.requests) == 1, f"must not retry: {server.requests!r}"


@pytest.mark.parametrize("missing", ["admission_id", "execution_generation"])
def test_h6_missing_identity_raises_without_any_request(server, missing):
    status = dict(UNKNOWN)
    del status[missing]
    with pytest.raises(RuntimeError) as info:
        gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run_1", status)
    assert not isinstance(info.value, NotImplementedError), "unimplemented stub is not an error contract"
    assert missing in str(info.value), f"message should name the missing key: {info.value!s}"
    assert server.requests == [], f"no request may be sent when {missing} is missing: {server.requests!r}"


def test_h7_connection_refused_is_runtime_error():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    with pytest.raises(RuntimeError) as info:
        gateway_chat._resolve_gateway_unknown_run(f"http://127.0.0.1:{port}", "k1", "run_1", dict(UNKNOWN))
    assert not isinstance(info.value, (urllib.error.URLError, OSError, NotImplementedError)), "transport errors must be wrapped"
    assert str(info.value), "message must name the transport cause"


def test_h8_redirect_is_not_followed(server):
    server.redirect_to = "/elsewhere"
    with pytest.raises(RuntimeError) as info:
        gateway_chat._resolve_gateway_unknown_run(server.base_url, "k1", "run_1", dict(UNKNOWN))
    assert not isinstance(info.value, NotImplementedError), "unimplemented stub is not an error contract"
    paths = [r["path"] for r in server.requests]
    assert "/elsewhere" not in paths, f"redirect was followed: {paths!r}"
    assert paths == ["/v1/runs/run_1/resolve-unknown"], f"unexpected requests {paths!r}"


# ------------------------------------------------------- reattach path (A) --

@pytest.fixture
def isolated_sessions(tmp_path, monkeypatch):
    session_dir = tmp_path / "sessions"
    session_dir.mkdir()
    monkeypatch.setattr(models, "SESSION_DIR", session_dir)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", session_dir / "_index.json")
    monkeypatch.setattr(models, "SESSIONS", OrderedDict())
    monkeypatch.setenv("HERMES_WEBUI_CHAT_BACKEND", "gateway")
    monkeypatch.setenv("HERMES_WEBUI_GATEWAY_USE_RUNS_API", "1")
    monkeypatch.setenv("HERMES_WEBUI_GATEWAY_BASE_URL", "http://gateway.local")
    monkeypatch.setattr(gateway_chat, "GATEWAY_REATTACH_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(gateway_chat, "_gateway_reasoning_effort_for_request", lambda *a, **k: None)
    monkeypatch.setattr(streaming, "_load_webui_prefill_context", lambda cfg: {
        "status": "not_configured", "source": "none", "label": "", "message_count": 0, "messages": [],
    })
    monkeypatch.setattr(streaming, "_prefill_messages_with_webui_context", lambda ctx, cfg: [])
    monkeypatch.setattr(gateway_chat, "_open_gateway_run_events", _events_http_error(404))
    return session_dir


def _events_http_error(code):
    def fail(base_url, headers, run_id, last_seq=-1):
        raise urllib.error.HTTPError(f"{base_url}/v1/runs/{run_id}/events", code, "no", Message(), io.BytesIO(b""))
    return fail


def _orphaned_gateway_turn(run_id="run_survivor", stream_id="stream-before-restart"):
    s = new_session()
    s.messages = [
        {"role": "user", "content": "earlier", "timestamp": 0.5},
        {"role": "assistant", "content": "earlier reply", "timestamp": 0.6},
    ]
    s.active_stream_id = stream_id
    s.pending_user_message = "long task"
    s.pending_attachments = []
    s.pending_started_at = 1.0
    s.pending_user_source = "webui"
    s.gateway_run = {"run_id": run_id, "stream_id": stream_id, "regeneration": False, "goal_related": False}
    s.save()
    models.SESSIONS.clear()
    with STREAMS_LOCK:
        STREAMS.pop(stream_id, None)
    ACTIVE_RUNS.pop(stream_id, None)
    return s.session_id, stream_id


def _saved(session_id):
    return json.loads((models.SESSION_DIR / f"{session_id}.json").read_text())


def _wait_for_reattach_threads(timeout=10.0):
    for thread in threading.enumerate():
        if thread.name.startswith("gateway-reattach-"):
            thread.join(timeout)
            assert not thread.is_alive(), "reattach worker did not settle"


class CappedStatus:
    """Scripted _get_gateway_run_status; repeats the last entry; after HARNESS_CAP calls answers failed."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def __call__(self, base_url, api_key, run_id):
        self.calls += 1
        if self.calls > HARNESS_CAP:
            return {"status": "failed", "error": "harness cap"}
        idx = min(self.calls - 1, len(self.script) - 1)
        return dict(self.script[idx])


class FakeResolve:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def __call__(self, base_url, api_key, run_id, status):
        self.calls.append((base_url, api_key, run_id, dict(status)))
        if self.error is not None:
            raise self.error


def _reattach(monkeypatch, script, resolve):
    status = CappedStatus(script)
    monkeypatch.setattr(gateway_chat, "_get_gateway_run_status", status)
    monkeypatch.setattr(gateway_chat, "_resolve_gateway_unknown_run", resolve)
    sid, stream_id = _orphaned_gateway_turn()
    resumed = gateway_chat.resume_gateway_runs_after_restart()
    assert resumed == [sid], f"expected the orphaned turn to be reattached, got {resumed!r}"
    _wait_for_reattach_threads()
    return sid, stream_id, status


def _assert_settled_with_error(sid, stream_id, needle):
    data = _saved(sid)
    msgs = data["messages"]
    assert len(msgs) >= 2, f"messages too short: {msgs!r}"
    assert msgs[-2].get("role") == "user" and msgs[-2].get("content") == "long task", f"user message lost: {msgs[-2:]!r}"
    last = msgs[-1]
    assert last.get("role") == "assistant", f"last row is not assistant-side: {last!r}"
    assert last.get("_error") is True, f"last row is not an error row: {last!r}"
    text = str(last.get("content"))
    assert needle in text, f"error row lacks {needle!r}; content={text[:500]!r}"
    assert data.get("active_stream_id") is None, "active_stream_id not cleared"
    assert data.get("pending_user_message") is None, "pending_user_message not cleared"
    assert data.get("gateway_run") is None, "gateway_run not cleared"
    with STREAMS_LOCK:
        assert stream_id not in STREAMS, "stream channel still registered"


def test_a1_unknown_after_running_resolves_once_and_settles_error(isolated_sessions, monkeypatch):
    resolve = FakeResolve()
    sid, stream_id, status = _reattach(monkeypatch, [{"status": "running"}, UNKNOWN], resolve)
    assert len(resolve.calls) == 1, f"resolve must be called exactly once, got {resolve.calls!r}"
    _base, _key, run_id, payload = resolve.calls[0]
    assert run_id == "run_survivor"
    assert payload == UNKNOWN, f"resolve got a different status payload: {payload!r}"
    _assert_settled_with_error(sid, stream_id, gateway_chat.GATEWAY_UNKNOWN_RUN_MESSAGE)


def test_a2_resolve_failure_settles_with_discard_failed_message(isolated_sessions, monkeypatch):
    resolve = FakeResolve(error=RuntimeError("boom 409"))
    sid, stream_id, status = _reattach(monkeypatch, [{"status": "running"}, UNKNOWN], resolve)
    assert len(resolve.calls) == 1, f"no retry allowed, resolve calls: {resolve.calls!r}"
    expected = gateway_chat.GATEWAY_UNKNOWN_RUN_DISCARD_FAILED_MESSAGE.format(reason="boom 409")
    assert "could not be discarded: boom 409" in expected
    _assert_settled_with_error(sid, stream_id, expected)


def test_a3_padded_mixed_case_unknown_is_unknown(isolated_sessions, monkeypatch):
    resolve = FakeResolve()
    padded = {**UNKNOWN, "status": " Unknown "}
    sid, stream_id, status = _reattach(monkeypatch, [padded], resolve)
    assert len(resolve.calls) == 1, f"padded status must count as unknown, resolve calls: {resolve.calls!r}"
    assert resolve.calls[0][3] == padded
    _assert_settled_with_error(sid, stream_id, gateway_chat.GATEWAY_UNKNOWN_RUN_MESSAGE)


def test_a4_status_not_polled_after_unknown(isolated_sessions, monkeypatch):
    resolve = FakeResolve()
    sid, stream_id, status = _reattach(monkeypatch, [{"status": "running"}, {"status": "running"}, UNKNOWN], resolve)
    assert status.calls == 3, f"status must be polled exactly 3 times (running, running, unknown), got {status.calls}"
    assert len(resolve.calls) == 1


def test_a5_running_then_completed_unchanged(isolated_sessions, monkeypatch):
    resolve = FakeResolve()
    script = [{"status": "running"}, {"status": "running"}, {"status": "completed", "output": "the final answer"}]
    sid, stream_id, status = _reattach(monkeypatch, script, resolve)
    assert resolve.calls == [], "resolve must never be called for non-unknown statuses"
    assert status.calls == 3, f"expected 3 polls, got {status.calls}"
    data = _saved(sid)
    last = data["messages"][-1]
    assert last.get("role") == "assistant" and not last.get("_error"), f"unexpected last row {last!r}"
    assert "the final answer" in str(last.get("content")), f"answer missing: {last!r}"
    assert data.get("active_stream_id") is None


# ------------------------------------------------------------ live path (B) --

BASE_URL = "http://gateway.test"
RUN_ID = "run-unknown-live"
STREAM_ID = "unknown-live-stream"


class _Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


class _Cancel:
    def __init__(self, clock):
        self._clock = clock

    def is_set(self):
        return False

    def set(self):
        pass

    def wait(self, timeout=None):
        self._clock.now += float(timeout or 0.0)
        return False


class _EofResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter([b": keepalive", b""])


class _EofUrlopen:
    def __init__(self):
        self.calls = 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        if self.calls > 200:
            raise AssertionError("harness: events reopened more than 200 times")
        return _EofResponse()


def _run_live(monkeypatch, resolve):
    clock = _Clock()
    status = CappedStatus([{"status": "running"}, UNKNOWN])
    urlopen = _EofUrlopen()
    import api.route_approvals as ra
    monkeypatch.setattr(gateway_chat, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(gateway_chat, "_admit_gateway_run", lambda *a, **k: RUN_ID)
    monkeypatch.setattr(gateway_chat, "_get_gateway_run_status", status)
    monkeypatch.setattr(gateway_chat, "_resolve_gateway_unknown_run", resolve)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ra, "settle_gateway_pending_run", lambda *a, **k: (0, None, 0))
    gateway_chat.STREAM_PARTIAL_TEXT[STREAM_ID] = ""
    events = []
    try:
        try:
            result = gateway_chat._run_gateway_runs_api_streaming(
                "sess-unknown-live", "hi", "test-model", "/tmp", STREAM_ID,
                BASE_URL, "test-key", [], {},
                put_gateway_event=lambda name, payload: events.append((name, payload)),
                cancel_event=_Cancel(clock),
                on_seq=None,
            )
        except RuntimeError as exc:
            result = exc
    finally:
        gateway_chat.STREAM_PARTIAL_TEXT.pop(STREAM_ID, None)
    return result, status, events


def test_b1_live_unknown_resolves_once_and_raises_message(monkeypatch):
    resolve = FakeResolve()
    result, status, events = _run_live(monkeypatch, resolve)
    assert len(resolve.calls) == 1, f"resolve must be called exactly once, got {resolve.calls!r}"
    assert resolve.calls[0][2] == RUN_ID
    assert resolve.calls[0][3] == UNKNOWN, f"resolve got {resolve.calls[0][3]!r}"
    assert isinstance(result, RuntimeError), f"turn must raise RuntimeError, got {result!r}"
    assert gateway_chat.GATEWAY_UNKNOWN_RUN_MESSAGE in str(result)
    assert "send the message again" in str(result)
    assert status.calls == 2, f"status must not be polled after unknown (running, unknown), got {status.calls}"


def test_b2_live_resolve_failure_raises_discard_failed(monkeypatch):
    resolve = FakeResolve(error=RuntimeError("boom 409"))
    result, status, events = _run_live(monkeypatch, resolve)
    assert len(resolve.calls) == 1, f"no retry allowed, got {resolve.calls!r}"
    assert isinstance(result, RuntimeError), f"turn must raise RuntimeError, got {result!r}"
    expected = gateway_chat.GATEWAY_UNKNOWN_RUN_DISCARD_FAILED_MESSAGE.format(reason="boom 409")
    assert expected in str(result), f"wrong error text: {result!s}"
    assert "could not be discarded: boom 409" in str(result)
    assert status.calls == 2, f"status must not be polled after unknown, got {status.calls}"
