"""Fail-closed, process-local maintenance admission for the legacy WebUI.

Importing this module does not install hooks or read/create control credentials.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import types
from urllib.parse import urlparse


class MaintenanceBusy(RuntimeError):
    """New work was refused by the maintenance fence."""


class MaintenanceError(RuntimeError):
    """A maintenance safety prerequisite could not be proved."""


def _load_control_key(home):
    """Use descriptor-relative, no-follow operations; never log secret data.

    Existing unsafe modes/owners/links are refused, not silently repaired.
    This protocol is intentionally unavailable on platforms without POSIX fds.
    """
    fds = []
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        home = Path(home).absolute()
        fd = os.open(home.anchor, flags)
        fds.append(fd)
        for part in home.parts[1:]:
            fd = os.open(part, flags, dir_fd=fd)
            fds.append(fd)
        if os.fstat(fd).st_uid != os.geteuid():
            raise ValueError("unsafe owner")
        for part in ("runtime", "webui-maintenance"):
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            fd = os.open(part, flags, dir_fd=fd)
            fds.append(fd)
            info = os.fstat(fd)
            mode = stat.S_IMODE(info.st_mode)
            if info.st_uid != os.geteuid() or mode & 0o022:
                raise ValueError("unsafe directory")
            if part == "webui-maintenance" and mode != 0o700:
                raise ValueError("unsafe directory")
        try:
            key_fd = os.open("control.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL
                             | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        except FileExistsError:
            pass
        else:
            with os.fdopen(key_fd, "wb") as key_file:
                key_file.write((secrets.token_hex(32) + "\n").encode("ascii"))
                key_file.flush()
                os.fsync(key_file.fileno())
            os.fsync(fd)
        key_fd = os.open("control.key", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK, dir_fd=fd)
        fds.append(key_fd)
        info = os.fstat(key_fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("unsafe key file")
        key = os.read(key_fd, 256).decode("ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("invalid key file")
        return key
    except Exception:
        raise MaintenanceError("control key unavailable") from None
    finally:
        for fd in reversed(fds):
            os.close(fd)


class Fence:
    def __init__(self, snapshot):
        self.lock = threading.RLock()
        self.snapshot = snapshot
        self.active = 0
        self.closed = False
        self.lease = None
        self.owner = None
        self.restarting = False

    @contextmanager
    def admission(self):
        with self.lock:
            if self.closed:
                raise MaintenanceBusy("WebUI maintenance in progress")
            self.active += 1
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1

    def status(self):
        with self.lock:
            return {"ok": True, "protocol": 1, "pid": os.getpid(),
                    "accepting": not self.closed, "maintenance": self.closed,
                    "active_admissions": self.active, **self._snapshot()}

    def _snapshot(self):
        try:
            result = self.snapshot()
            if not isinstance(result, dict):
                raise ValueError("unknown work state")
            return result
        except Exception:
            return {"proof": False, "active_streams": None, "active_runs": None}

    def _idle(self, snapshot):
        return (not self.active and snapshot.get("proof", True) is True
                and type(snapshot.get("active_streams")) is int
                and snapshot["active_streams"] == 0
                and type(snapshot.get("active_runs")) is int
                and snapshot["active_runs"] == 0)

    def prepare(self, owner):
        with self.lock:
            if self.closed:
                return {"ok": False, "reason": "held"}
            self.closed = True
            snapshot = self._snapshot()
            if not self._idle(snapshot):
                self.closed = False
                return {"ok": False, "reason": "busy"}
            self.lease = secrets.token_urlsafe(32)
            self.owner = dict(owner)
            return {"ok": True, "idle": True, "lease_id": self.lease, "pid": os.getpid()}

    def cancel(self, lease_id):
        with self.lock:
            if not self.lease or not secrets.compare_digest(self.lease, str(lease_id)):
                return {"ok": False, "reason": "invalid_lease"}
            if self.restarting:
                return {"ok": False, "reason": "restarting"}
            self.lease = None
            self.owner = None
            self.closed = False
            return {"ok": True, "accepting": True}


_installation = None
_install_lock = threading.RLock()


class _Installation:
    def __init__(self, handler_class, home):
        from api import config
        self.config = config
        self._key = _load_control_key(home)
        self._hooks = []
        self.ready = False
        self.fence = Fence(self._snapshot)
        try:
            for name in ("do_GET", "_handle_write"):
                self._patch(getattr(handler_class, name), self._http)
            self.ready = True
        except Exception:
            self._uninstall_for_tests()
            raise MaintenanceError("maintenance installation unavailable") from None

    def _patch(self, function, dispatch):
        """Change the original object, so imported/captured aliases are fenced."""
        if not isinstance(function, types.FunctionType) or function.__code__.co_freevars:
            raise MaintenanceError("unsupported admission boundary")
        old_code = function.__code__
        original = types.FunctionType(old_code, function.__globals__, function.__name__,
                                      function.__defaults__, function.__closure__)
        original.__kwdefaults__ = function.__kwdefaults__
        helper = "_webui_maintenance_" + secrets.token_hex(12)

        def invoke(*args, **kwargs):
            return dispatch(original, *args, **kwargs)

        namespace = {}
        exec(compile("def trampoline(*args, **kwargs):\n    return " + helper
                     + "(*args, **kwargs)\n", __file__, "exec"), namespace)
        new_code = namespace["trampoline"].__code__
        function.__globals__[helper] = invoke
        function.__code__ = new_code
        self._hooks.append((function, old_code, new_code, helper))

    def _snapshot(self):
        result = {"active_streams": None, "active_runs": None, "proof": self.ready}
        for attr, lock_name, name in (("STREAMS", "STREAMS_LOCK", "active_streams"),
                                      ("ACTIVE_RUNS", "ACTIVE_RUNS_LOCK", "active_runs")):
            lock = getattr(self.config, lock_name)
            if not lock.acquire(blocking=False):
                result["proof"] = False
                continue
            try:
                registry = getattr(self.config, attr)
                if not isinstance(registry, dict):
                    result["proof"] = False
                else:
                    result[name] = len(registry)
            finally:
                lock.release()
        return result

    def _http(self, original, handler, *args, **kwargs):
        from api.helpers import j
        path = urlparse(handler.path).path.lower()
        if path.startswith("/api/maintenance/"):
            return self._control(handler, path)
        if path == "/health" and handler.command == "GET":
            if self.fence.closed:
                return j(handler, {"status": "ok", "maintenance": True,
                                   "active_streams": 0, "active_runs": 0})
            return original(handler, *args, **kwargs)
        try:
            with self.fence.admission():
                return original(handler, *args, **kwargs)
        except MaintenanceBusy:
            handler.close_connection = True  # do not reuse unread request bodies
            return j(handler, {"ok": False, "reason": "maintenance", "retryable": True}, status=503)

    def _control(self, handler, path):
        from api.helpers import j
        handler.close_connection = True
        authorization = handler.headers.get("Authorization", "")
        try:
            authorized = secrets.compare_digest(authorization, "Bearer " + self._key)
        except TypeError:
            authorized = False
        if not authorized:
            return j(handler, {"ok": False, "reason": "unauthorized"}, status=401)
        action = path.removeprefix("/api/maintenance/")
        if action == "status" and handler.command == "GET":
            return j(handler, self.fence.status())
        if action not in ("prepare", "cancel", "restart") or handler.command != "POST":
            return j(handler, {"ok": False, "reason": "method_not_allowed"}, status=405)
        try:
            length = int(handler.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096 or handler.headers.get("Transfer-Encoding"):
                raise ValueError("invalid body")
            body = json.loads(handler.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("invalid body")
        except (ValueError, UnicodeError):
            return j(handler, {"ok": False, "reason": "invalid_body"}, status=400)
        if action == "prepare":
            result = self.fence.prepare(body)
        elif action == "cancel":
            result = self.fence.cancel(body.get("lease_id"))
        else:
            result = {"ok": False, "reason": "restart_unavailable"}
        return j(handler, result, status=200 if result["ok"] else 409)

    def _uninstall_for_tests(self):
        global _installation
        for function, old_code, new_code, helper in reversed(self._hooks):
            if function.__code__ is new_code:
                function.__code__ = old_code
            function.__globals__.pop(helper, None)
        self._hooks.clear()
        if _installation is self:
            _installation = None


def install(*, handler_class=None, home=None):
    """Idempotent startup/live installer. Does not stop or restart anything."""
    global _installation
    with _install_lock:
        if _installation is not None:
            return {"ok": True, "protocol": 1, "pid": os.getpid()}
        if handler_class is None:
            for module_name in ("__main__", "server"):
                module = sys.modules.get(module_name)
                candidate = getattr(module, "Handler", None)
                if candidate is not None and hasattr(candidate, "_handle_write"):
                    handler_class = candidate
                    break
        if handler_class is None:
            raise MaintenanceError("WebUI handler unavailable")
        if home is None:
            from api.config import _DEFAULT_STATE_HOME
            home = _DEFAULT_STATE_HOME  # pinned at server startup, not a worker's env
        _installation = _Installation(handler_class, home)
        return {"ok": True, "protocol": 1, "pid": os.getpid()}
