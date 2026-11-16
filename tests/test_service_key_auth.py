"""Narrow loopback service key for the Smith auto-resume supervisor.

All keys here are synthetic. The WebUI stores only a SHA-256 digest; the feature is
off unless a private digest file exists, and it never widens beyond four exact routes.
"""
import hashlib
import io
import os
from types import SimpleNamespace

import pytest

from api import auth

KEY = "SYNTHETIC-service-key-0123456789abcdef0123456789abcdef"
ALLOWED = [
    ("GET", "/api/provider/quota"),
    ("GET", "/api/sessions"),
    ("GET", "/api/session"),
    ("POST", "/api/chat/start"),
]


class Headers(dict):
    def get(self, name, default=None):
        for key, value in self.items():
            if key.lower() == name.lower():
                return value
        return default


class Handler:
    def __init__(self, method="GET", headers=None, client=("127.0.0.1", 50000)):
        self.command = method
        self.headers = Headers(headers or {})
        self.client_address = client
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status, *args):
        self.status = status

    def send_header(self, *args):
        pass

    def end_headers(self):
        pass


def digest_file(tmp_path, key=KEY, mode=0o600):
    path = tmp_path / "service-key.sha256"
    path.write_text(hashlib.sha256(key.encode()).hexdigest() + "\n")
    path.chmod(mode)
    return path


@pytest.fixture
def enabled(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth, "ensure_trusted_auth_session", lambda handler: None)
    monkeypatch.setenv("HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE", str(tmp_path / "service-key.sha256"))
    return tmp_path


def check(method, path, key=KEY, extra=None, client=("127.0.0.1", 50000)):
    headers = dict(extra or {})
    if key is not None:
        headers["X-Hermes-Service-Key"] = key
    handler = Handler(method, headers, client)
    return auth.check_auth(handler, SimpleNamespace(path=path, query="")), handler


def test_feature_is_off_without_a_private_digest_file(enabled):
    allowed, handler = check("GET", "/api/sessions")
    assert allowed is False and handler.status == 401


@pytest.mark.parametrize("method,path", ALLOWED)
def test_valid_key_opens_exactly_the_four_routes(enabled, method, path):
    digest_file(enabled)
    allowed, handler = check(method, path)
    assert allowed is True and handler.status is None


@pytest.mark.parametrize("key", [None, "", "wrong", KEY + "x", KEY.upper()])
def test_missing_or_wrong_key_is_rejected(enabled, key):
    digest_file(enabled)
    allowed, handler = check("GET", "/api/sessions", key=key)
    assert allowed is False and handler.status == 401


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/settings"), ("GET", "/api/chat/start"), ("POST", "/api/sessions"),
    ("POST", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/session/delete"),
    ("GET", "/api/sessions/"), ("GET", "/api/session/abc"), ("PUT", "/api/chat/start"),
    ("POST", "/api/provider/quota"), ("GET", "/api/auth/sessions"), ("POST", "/api/chat/start/x"),
    ("GET", "/api/extensions/status"), ("POST", "/api/terminal/start"),
])
def test_valid_key_never_opens_any_other_route_or_method(enabled, method, path):
    digest_file(enabled)
    allowed, handler = check(method, path)
    assert allowed is False and handler.status == 401


@pytest.mark.parametrize("header", [
    {"Origin": "http://127.0.0.1:8787"}, {"Sec-Fetch-Site": "same-origin"},
    {"Referer": "http://127.0.0.1:8787/"},
    {"X-Forwarded-For": "203.0.113.5"}, {"Forwarded": "for=203.0.113.5"}, {"X-Real-IP": "203.0.113.5"},
])
def test_browser_and_proxied_requests_cannot_use_the_key(enabled, header):
    digest_file(enabled)
    allowed, handler = check("GET", "/api/sessions", extra=header)
    assert allowed is False and handler.status == 401


@pytest.mark.parametrize("client", [("203.0.113.5", 1), ("10.0.0.2", 1), ("::ffff:10.0.0.2", 1), None, ()])
def test_only_loopback_peers_can_use_the_key(enabled, client):
    digest_file(enabled)
    allowed, handler = check("GET", "/api/sessions", client=client)
    assert allowed is False and handler.status == 401


@pytest.mark.parametrize("client", [("127.0.0.1", 1), ("::1", 1), ("::ffff:127.0.0.1", 1)])
def test_loopback_forms_are_accepted(enabled, client):
    digest_file(enabled)
    allowed, _ = check("GET", "/api/sessions", client=client)
    assert allowed is True


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o666, 0o604])
def test_group_or_world_accessible_digest_disables_the_feature(enabled, mode):
    digest_file(enabled, mode=mode)
    allowed, handler = check("GET", "/api/sessions")
    assert allowed is False and handler.status == 401


def test_symlink_and_malformed_digest_files_disable_the_feature(enabled):
    target = enabled / "other"
    target.write_text(hashlib.sha256(KEY.encode()).hexdigest())
    target.chmod(0o600)
    (enabled / "service-key.sha256").symlink_to(target)
    assert check("GET", "/api/sessions")[0] is False
    (enabled / "service-key.sha256").unlink()
    for content in ("", "not-hex", "ab" * 31, hashlib.sha256(KEY.encode()).hexdigest() + "00"):
        path = enabled / "service-key.sha256"
        path.write_text(content)
        path.chmod(0o600)
        assert check("GET", "/api/sessions")[0] is False
        path.unlink()


def test_rotation_takes_effect_on_the_next_request(enabled):
    digest_file(enabled)
    assert check("GET", "/api/sessions")[0] is True
    digest_file(enabled, key="SYNTHETIC-rotated-key-fedcba9876543210fedcba9876543210")
    assert check("GET", "/api/sessions")[0] is False
    (enabled / "service-key.sha256").unlink()
    assert check("GET", "/api/sessions", key="SYNTHETIC-rotated-key-fedcba9876543210fedcba9876543210")[0] is False


def test_oversized_header_is_rejected_without_error(enabled):
    digest_file(enabled)
    allowed, handler = check("GET", "/api/sessions", key="k" * 100000)
    assert allowed is False and handler.status == 401


def test_when_authentication_is_disabled_nothing_changes(monkeypatch):
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: False)
    assert auth.check_auth(Handler("GET"), SimpleNamespace(path="/api/sessions", query="")) is True


def test_the_key_does_not_replace_the_normal_login_for_other_requests(enabled):
    digest_file(enabled)
    allowed, handler = check("GET", "/api/sessions", key=None)
    assert allowed is False and handler.status == 401
    assert not hasattr(handler, "_service_key_authenticated")
