"""Maintenance protocol uses disposable state; never restarts a real server."""
from __future__ import annotations

import importlib
import http.client
import json
import os
import secrets
import stat
import threading

import pytest


def maintenance():
    try:
        return importlib.import_module("api.maintenance")
    except ModuleNotFoundError as exc:
        if exc.name == "api.maintenance":
            pytest.fail("maintenance admission fence is not implemented")
        raise


def test_idle_prepare_closes_admission_until_exact_lease_cancel():
    m = maintenance()
    fence = m.Fence(lambda: {"active_streams": 0, "active_runs": 0})
    result = fence.prepare({"owner": "test", "owner_pid": 123, "owner_start": "456"})
    assert result["ok"] is True and result["idle"] is True
    assert fence.status()["accepting"] is False
    with pytest.raises(m.MaintenanceBusy):
        with fence.admission():
            pytest.fail("held fence admitted new work")
    assert fence.cancel("not-the-lease")["ok"] is False
    assert fence.status()["maintenance"] is True
    assert fence.cancel(result["lease_id"])["ok"] is True
    with fence.admission():
        assert fence.status()["active_admissions"] == 1
    assert fence.status()["active_admissions"] == 0


@pytest.mark.parametrize("snapshot", [
    {}, {"active_streams": 0}, {"active_streams": 0, "active_runs": None},
    {"active_streams": 0, "active_runs": 0, "proof": False},
    {"active_streams": 1, "active_runs": 0},
    {"active_streams": 0, "active_runs": 1},
])
def test_unknown_or_busy_snapshot_never_leaves_a_lease(snapshot):
    fence = maintenance().Fence(lambda: snapshot)
    assert fence.prepare({"owner": "test", "owner_pid": 1, "owner_start": "1"}) == {
        "ok": False, "reason": "busy"}
    assert fence.status()["accepting"] is True
    assert fence.lease is None


def test_concurrent_admission_keeps_prepare_busy_without_serializing_work():
    fence = maintenance().Fence(lambda: {"active_streams": 0, "active_runs": 0})
    barrier = threading.Barrier(3)
    finish = threading.Event()

    def worker():
        with fence.admission():
            barrier.wait(timeout=3)
            finish.wait(timeout=3)

    workers = [threading.Thread(target=worker) for _ in range(2)]
    for worker in workers:
        worker.start()
    try:
        barrier.wait(timeout=3)
        assert fence.status()["active_admissions"] == 2
        assert fence.prepare({"owner": "test", "owner_pid": 1, "owner_start": "1"})["reason"] == "busy"
    finally:
        finish.set()
        for worker in workers:
            worker.join(timeout=3)
    assert fence.status()["active_admissions"] == 0


def test_failed_probe_is_busy_and_not_an_abandoned_hold():
    def unavailable():
        raise RuntimeError("unavailable")

    fence = maintenance().Fence(unavailable)
    assert fence.prepare({"owner": "test", "owner_pid": 1, "owner_start": "1"}) == {
        "ok": False, "reason": "busy"}
    assert fence.closed is False and fence.lease is None


def test_control_key_is_created_privately_and_never_returned_in_diagnostics(tmp_path, capsys):
    m = maintenance()
    home = tmp_path / "home"
    home.mkdir()
    key = m._load_control_key(home)
    path = home / "runtime" / "webui-maintenance" / "control.key"
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.stat().st_uid == os.geteuid()
    assert secrets.compare_digest(key, m._load_control_key(home))
    assert len(key) == 64
    assert key not in repr(m.Fence(lambda: {}).status())
    assert key not in capsys.readouterr().out


@pytest.mark.parametrize("unsafe", ["key_symlink", "directory_symlink", "home_symlink", "public_key", "public_directory", "hardlink"])
def test_unsafe_control_key_paths_fail_without_disclosing_content(tmp_path, unsafe):
    m = maintenance()
    home = tmp_path / "home"
    home.mkdir()
    m._load_control_key(home)
    directory = home / "runtime" / "webui-maintenance"
    key = directory / "control.key"
    if unsafe == "key_symlink":
        key.rename(directory / "saved")
        key.symlink_to(directory / "saved")
    elif unsafe == "directory_symlink":
        directory.rename(directory.with_name("saved"))
        directory.symlink_to(directory.with_name("saved"), target_is_directory=True)
    elif unsafe == "home_symlink":
        home.rename(tmp_path / "saved")
        home.symlink_to(tmp_path / "saved", target_is_directory=True)
    elif unsafe == "public_key":
        key.chmod(0o644)
    elif unsafe == "public_directory":
        directory.chmod(0o755)
    else:
        os.link(key, directory / "linked")
    with pytest.raises(m.MaintenanceError, match="control key unavailable"):
        m._load_control_key(home)


@pytest.fixture
def maintenance_http(tmp_path, monkeypatch):
    from server import Handler, QuietHTTPServer
    from api import config
    from api import routes, streaming, background_process

    m = maintenance()
    home = tmp_path / "server-home"
    home.mkdir()
    monkeypatch.setattr(config, "STREAMS", {})
    monkeypatch.setattr(config, "ACTIVE_RUNS", {})
    aliases = {"turn": routes.start_session_turn, "register": config.register_active_run,
               "worker": streaming._run_agent_streaming,
               "title": streaming._run_background_title_update,
               "drain": background_process.drain_deferred_wakeups_for_session}
    m.install(handler_class=Handler, home=home)
    instance = m._installation
    instance.test_aliases = aliases
    server = QuietHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    key = (home / "runtime/webui-maintenance/control.key").read_text().strip()

    def request(path, body=None, *, authorized=True, method=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if authorized:
            headers["Authorization"] = "Bearer " + key
        try:
            connection.request(method or ("GET" if body is None else "POST"), path,
                               body=None if body is None else json.dumps(body), headers=headers)
            response = connection.getresponse()
            raw = response.read()
            assert key.encode() not in raw, "control key leaked in HTTP response"
            return response.status, json.loads(raw)
        finally:
            connection.close()

    try:
        yield request, instance
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        instance._uninstall_for_tests()


def test_real_http_requires_control_bearer_even_without_webui_auth(maintenance_http, capsys):
    request, instance = maintenance_http
    assert request("/api/maintenance/status", authorized=False) == (401, {"ok": False, "reason": "unauthorized"})
    for action in ("prepare", "cancel", "restart"):
        assert request("/api/maintenance/" + action, {}, authorized=False)[0] == 401
    code, status = request("/api/maintenance/status")
    assert code == 200
    assert status["ok"] is True and status["protocol"] == 1
    assert status["accepting"] is True and status["maintenance"] is False
    assert status["pid"] == os.getpid()
    assert status["active_admissions"] == status["active_runs"] == status["active_streams"] == 0
    assert instance._key not in capsys.readouterr().out


def test_real_http_prepare_rejects_mutations_and_wrong_cancel(maintenance_http):
    request, instance = maintenance_http
    code, prepared = request("/api/maintenance/prepare", {"owner": "test", "owner_pid": 123, "owner_start": "456"})
    assert code == 200 and prepared["idle"] is True
    assert request("/api/chat/start", {"session_id": "missing", "message": "must not start"})[0] == 503
    for method in ("PUT", "PATCH", "DELETE"):
        assert request("/api/session/update", {}, method=method)[0] == 503
    assert request("/api/maintenance/cancel", {"lease_id": "wrong"})[0] == 409
    assert instance.fence.status()["maintenance"] is True
    assert request("/api/maintenance/prepare", {"owner": "other", "owner_pid": 222, "owner_start": "333"})[0] == 409
    assert request("/api/maintenance/cancel", {"lease_id": prepared["lease_id"]}) == (200, {"ok": True, "accepting": True})


def test_preexisting_function_aliases_cannot_bypass_held_fence(maintenance_http):
    request, instance = maintenance_http
    assert request("/api/maintenance/prepare", {"owner": "test", "owner_pid": 123, "owner_start": "456"})[0] == 200
    aliases = instance.test_aliases
    refused = aliases["turn"]("no-session", "deferred prompt")
    assert refused.get("_status") == 503 and refused.get("retryable") is True
    assert refused.get("error") == "maintenance"
    for name, args in (("register", ("must-not-register",)),
                       ("worker", ("no-session", "prompt", "model", ".", "no-stream")),
                       ("title", ("no-session", "user", "assistant", "title", lambda *a: None))):
        with pytest.raises(maintenance().MaintenanceBusy):
            aliases[name](*args)
    assert aliases["drain"]("no-session") == 0


@pytest.mark.parametrize("registry", ["STREAMS", "ACTIVE_RUNS"])
def test_real_http_prepare_busy_has_no_lease(maintenance_http, registry):
    from api import config
    request, instance = maintenance_http
    getattr(config, registry)["existing-work"] = {}
    assert request("/api/maintenance/prepare", {"owner": "test", "owner_pid": 123, "owner_start": "456"}) == (409, {"ok": False, "reason": "busy"})
    assert instance.fence.status()["accepting"] is True
    assert instance.fence.lease is None


def test_background_thread_lifetime_is_busy_without_active_run(maintenance_http):
    request, instance = maintenance_http
    entered = threading.Event()
    finish = threading.Event()

    def background_title_job():
        entered.set()
        finish.wait(timeout=5)

    worker = threading.Thread(target=background_title_job)
    worker.start()
    try:
        assert entered.wait(timeout=3)
        assert instance.fence.status()["active_admissions"] > 0
        assert request("/api/maintenance/prepare", {"owner": "test", "owner_pid": 123, "owner_start": "456"}) == (409, {"ok": False, "reason": "busy"})
    finally:
        finish.set()
        worker.join(timeout=3)
    assert request("/api/maintenance/prepare", {"owner": "test", "owner_pid": 123, "owner_start": "456"})[0] == 200
    with pytest.raises(maintenance().MaintenanceBusy):
        threading.Thread(target=background_title_job).start()


def test_live_install_detects_work_started_before_counters_existed(tmp_path, monkeypatch):
    from server import Handler
    from api import config
    monkeypatch.setattr(config, "STREAMS", {})
    monkeypatch.setattr(config, "ACTIVE_RUNS", {})
    m = maintenance()
    home = tmp_path / "home"
    home.mkdir()
    entered = threading.Event()
    finish = threading.Event()

    def old_background_worker():
        entered.set()
        finish.wait(timeout=5)

    worker = threading.Thread(target=old_background_worker)
    worker.start()
    assert entered.wait(timeout=3)
    try:
        m.install(handler_class=Handler, home=home)
        instance = m._installation
        assert instance.fence.active == 0
        assert instance.fence.prepare({"owner": "test", "owner_pid": 1, "owner_start": "1"}) == {"ok": False, "reason": "busy"}
    finally:
        finish.set()
        worker.join(timeout=3)
        if m._installation:
            m._installation._uninstall_for_tests()
