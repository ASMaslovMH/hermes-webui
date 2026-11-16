"""ServiceClient tests with optional service key injection.

Synthetic keys and passwords; server is the fixture from test_service_client.py.
"""
import os, re, hashlib, stat
from unittest import TestCase

from tests.test_service_client import State, Handler, FixtureCase  # picked up via PYTHONPATH
from service_client import ServiceClient  # picked up via PYTHONPATH

S_KEY = "SYNTHETIC-SERVICE-KEY-0123456789abcdef0123456789abcdef"
S_PASSWORD = "SYNTHETIC-PASSWORD-7f3a"


def _make_digest_file(tmp_path, key=S_KEY):
    path = tmp_path / "service-key.sha256"
    path.write_text(hashlib.sha256(key.encode()).hexdigest() + "\n")
    path.chmod(0o600)
    return path


class KeyOnlyTest(FixtureCase):
    def setUp(self):
        super().setUp()
        # service key + NO password
        self.key_path = _make_digest_file(self.temp)
        os.environ['HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE'] = str(self.key_path)

    def tearDown(self):
        super().tearDown()
        if 'HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE' in os.environ:
            del os.environ['HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE']
        try:
            self.key_path.unlink()
        except OSError:
            pass

    def test_key_only_on_allowed_routes(self):
        client = ServiceClient(self.url, PROFILE,
                               service_key_provider=lambda: S_KEY)
        # Allowed GET routes should succeed with the key alone.
        for path in ('/api/sessions', '/api/provider/quota', '/api/session'):
            status, payload = client.request(path)
            self.assertEqual(status, 200, f"GET {path} should succeed with service key")
        # Allowed POST route should succeed with the key alone.
        status, payload = client.request('/api/chat/start', method='POST', payload={"session_id": "s1", "message": "hi"})
        self.assertEqual(status, 200, "POST /api/chat/start should succeed with service key")
        # Other routes should NOT get the key; they go through password auth (no password → 401).
        status, payload = client.request('/api/data')
        self.assertEqual(status, 401, "/api/data should return 401 (no key, no login)")
        # The key should not appear on /health (if such a route exists).
        status, payload = client.request('/health')
        self.assertEqual(status, 404, "/health should not be affected by the key")

    def test_key_absent_no_login_fallback(self):
        # Remove env var; fixture has no password, so 401 is expected.
        if 'HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE' in os.environ:
            del os.environ['HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE']
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/data')
        self.assertEqual(status, 401, "no key, no password → 401")
        self.assertEqual(self.state.count("POST", "/api/auth/login"), 0)

    def test_key_with_explicit_provider(self):
        # Pass a callback that returns a different key than the file.
        client = ServiceClient(self.url, PROFILE,
                               service_key_provider=lambda: "SYNTHETIC-OTHER-KEY")
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 401, "different provider key → 401")

    def test_key_env_var_only(self):
        # Only env var set, no provider callback; file was created in setUp.
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/provider/quota')
        self.assertEqual(status, 200, "env var key alone should work on allowed route")

    def test_digest_file_missing_disables_key(self):
        # Remove the file; env var still points somewhere.
        self.key_path.unlink(missing_ok=True)
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 401, "missing digest file → key disabled → 401")

    def test_wrong_digest_hex_disables_key(self):
        # Write bad hex into the file.
        self.key_path.write_text("not-hex\n")
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 401, "bad hex digest → key disabled → 401")

    def test_key_not_on_other_methods(self):
        # GET on /api/chat/start should NOT add the key.
        client = ServiceClient(self.url, PROFILE,
                               service_key_provider=lambda: S_KEY)
        status, payload = client.request('/api/chat/start', method='GET')
        self.assertEqual(status, 404, "GET /api/chat/start should not be affected by the key")


class WithLoginTest(FixtureCase):
    """Service key + password login should still work."""

    def setUp(self):
        super().setUp()
        os.environ['HERMES_WEBUI_PASSWORD'] = S_PASSWORD

    def tearDown(self):
        if 'HERMES_WEBUI_PASSWORD' in os.environ:
            del os.environ['HERMES_WEBUI_PASSWORD']
        super().tearDown()

    def test_key_then_login_still_works(self):
        # First request with key should succeed on allowed route.
        from service_client import ServiceClient
        client = ServiceClient(self.url, PROFILE,
                               service_key_provider=lambda: S_KEY)
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 200, "key should succeed on allowed route even with password set")
        # A subsequent request on a non-key route should still authenticate via password.
        status, payload = client.request('/api/data')
        self.assertEqual(status, 200, "password login should still work after key usage")


class RejectKeyTest(FixtureCase):
    """Bad or missing key should be rejected cleanly."""

    def setUp(self):
        super().setUp()
        # Write a wrong hex string into the file, env points there.
        path = _make_digest_file(self.temp, key="WRONG-HEX-1234567890abcdef1234567890abcdef")
        os.environ['HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE'] = str(path)

    def tearDown(self):
        super().tearDown()
        if 'HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE' in os.environ:
            del os.environ['HERMES_WEBUI_SERVICE_KEY_DIGEST_FILE']
        try:
            path.unlink()
        except OSError:
            pass

    def test_wrong_key_returns_401_no_login(self):
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 401, "wrong hex digest → 401, no login attempted")
        self.assertEqual(self.state.count("POST", "/api/auth/login"), 0)

    def test_empty_key_returns_401_no_login(self):
        # Empty file.
        path.write_text("")
        client = ServiceClient(self.url, PROFILE)
        status, payload = client.request('/api/sessions')
        self.assertEqual(status, 401, "empty digest file → 401, no login attempted")
        self.assertEqual(self.state.count("POST", "/api/auth/login"), 0)


if __name__ == "__main__":
    import unittest
    unittest.main()