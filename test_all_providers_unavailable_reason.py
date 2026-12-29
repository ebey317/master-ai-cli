#!/usr/bin/env python3
"""2026-12-16 follow-up: the Meta fix is live.  Now do the same for the
other cloud providers Sensei falls back to — _ask_nvidia, _ask_openrouter,
and _ask_ollama_cloud.  Each failure path must set _LAST_CLOUD_ERROR with
the real reason so the 'Pinned model unavailable' warning never falls back
to the generic text when the cause is known.

Same monkeypatch style as test_opencode_cloud_error_surfacing.py and
test_meta_unavailable_reason.py — no real network, no shell, no grep."""

import os
import sys
import unittest
import urllib.error

os.environ["SENSEI_TUI"] = "0"
sys.path.insert(0, os.path.dirname(__file__))

import master_ai  # noqa: E402


def _silence_log():
    master_ai.log = lambda *a, **k: None


# --------------------------------------------------------------------------- #
# NVIDIA direct
# --------------------------------------------------------------------------- #
class TestNvidiaUnavailableReason(unittest.TestCase):
    def setUp(self):
        _silence_log()
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        self._orig_cloud_allowed = master_ai._cloud_allowed
        self._orig_inject = master_ai._inject_identity
        self._orig_urlopen = master_ai.urllib.request.urlopen
        self._orig_tombstone = master_ai._tombstone_is_dead
        self._orig_keys = dict(master_ai.KEYS)
        self._orig_circuits = dict(master_ai._ROUTING_CLOUD_CIRCUITS)
        master_ai.KEYS["nvidia"] = "fake-nvidia-key"
        master_ai.KEYS["nvidia2"] = "fake-nvidia-key-2"

    def tearDown(self):
        master_ai._cloud_allowed = self._orig_cloud_allowed
        master_ai._inject_identity = self._orig_inject
        master_ai.urllib.request.urlopen = self._orig_urlopen
        master_ai._tombstone_is_dead = self._orig_tombstone
        master_ai.KEYS.clear()
        master_ai.KEYS.update(self._orig_keys)
        master_ai._ROUTING_CLOUD_CIRCUITS.clear()
        master_ai._ROUTING_CLOUD_CIRCUITS.update(self._orig_circuits)
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS.clear()
        except (AttributeError, ImportError):
            pass

    def _patch_common(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._tombstone_is_dead = lambda *_: False

    def _set_circuit(self, provider_key, reason, seconds):
        import time as _t

        master_ai._ROUTING_CLOUD_CIRCUITS[provider_key] = _t.time() + seconds
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS[provider_key] = str(reason)
        except (AttributeError, ImportError):
            pass

    def _fake_http_error(self, code, body=b"{}"):
        class _E(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__("https://nvidia", code, "Err", {}, None)

            def read(self):
                return body

        return _E(code)

    def test_timeout_sets_reason(self):
        self._patch_common()

        def fake_urlopen(req, timeout=90):
            raise urllib.error.URLError(TimeoutError("timed out"))

        master_ai.urllib.request.urlopen = fake_urlopen
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("timed out", reason.lower())
        self.assertIn("90", reason)

    def test_401_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(401)
        master_ai.urllib.request.urlopen = lambda req, timeout=90: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("401", reason)

    def test_403_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(403)
        master_ai.urllib.request.urlopen = lambda req, timeout=90: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("403", reason)

    def test_429_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(429)
        master_ai.urllib.request.urlopen = lambda req, timeout=90: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("429", reason)

    def test_404_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(404)
        master_ai.urllib.request.urlopen = lambda req, timeout=90: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("404", reason)

    def test_circuit_open_sets_reason(self):
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._tombstone_is_dead = lambda *_: False
        master_ai.KEYS["nvidia"] = "fake-nvidia-key"
        self._set_circuit("nvidia/test", "rate limit", 30)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertTrue("paused" in reason.lower() or "cooldown" in reason.lower())
        self.assertIn("rate limit", reason.lower())

    def test_missing_keys_sets_reason(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._tombstone_is_dead = lambda *_: False
        master_ai.KEYS.pop("nvidia", None)
        master_ai.KEYS.pop("nvidia2", None)
        result = master_ai._ask_nvidia(
            [{"role": "user", "content": "hi"}], "nvidia/test-model", "test", timeout=90
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)


# --------------------------------------------------------------------------- #
# OpenRouter
# --------------------------------------------------------------------------- #
class TestOpenRouterUnavailableReason(unittest.TestCase):
    def setUp(self):
        _silence_log()
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        self._orig_cloud_allowed = master_ai._cloud_allowed
        self._orig_inject = master_ai._inject_identity
        self._orig_urlopen = master_ai.urllib.request.urlopen
        self._orig_keys = dict(master_ai.KEYS)
        self._orig_circuits = dict(master_ai._ROUTING_CLOUD_CIRCUITS)
        master_ai.KEYS["openrouter"] = "fake-or-key"
        master_ai.KEYS.pop("openrouter2", None)

    def tearDown(self):
        master_ai._cloud_allowed = self._orig_cloud_allowed
        master_ai._inject_identity = self._orig_inject
        master_ai.urllib.request.urlopen = self._orig_urlopen
        master_ai.KEYS.clear()
        master_ai.KEYS.update(self._orig_keys)
        master_ai._ROUTING_CLOUD_CIRCUITS.clear()
        master_ai._ROUTING_CLOUD_CIRCUITS.update(self._orig_circuits)
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS.clear()
        except (AttributeError, ImportError):
            pass

    def _patch_common(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs

    def _set_circuit(self, provider_key, reason, seconds):
        import time as _t

        master_ai._ROUTING_CLOUD_CIRCUITS[provider_key] = _t.time() + seconds
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS[provider_key] = str(reason)
        except (AttributeError, ImportError):
            pass

    def _fake_http_error(self, code, body=b"{}"):
        class _E(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__("https://openrouter", code, "Err", {}, None)

            def read(self):
                return body

        return _E(code)

    def test_timeout_sets_reason(self):
        self._patch_common()

        def fake_urlopen(req, timeout=60):
            raise urllib.error.URLError(TimeoutError("timed out"))

        master_ai.urllib.request.urlopen = fake_urlopen
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("timed out", reason.lower())

    def test_401_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(401)
        master_ai.urllib.request.urlopen = lambda req, timeout=60: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("401", reason)

    def test_429_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(429)
        master_ai.urllib.request.urlopen = lambda req, timeout=60: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("429", reason)

    def test_404_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(404)
        master_ai.urllib.request.urlopen = lambda req, timeout=60: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("404", reason)

    def test_circuit_open_sets_reason(self):
        master_ai._inject_identity = lambda msgs: msgs
        master_ai.KEYS["openrouter"] = "fake-or-key"
        self._set_circuit("openrouter/test", "rate limit", 30)
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertTrue("paused" in reason.lower() or "cooldown" in reason.lower())

    def test_missing_key_sets_reason(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs
        master_ai.KEYS.pop("openrouter", None)
        master_ai.KEYS.pop("openrouter2", None)
        result = master_ai._ask_openrouter(
            [{"role": "user", "content": "hi"}],
            "nvidia/nemotron:free",
            "test",
            timeout=60,
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)


# --------------------------------------------------------------------------- #
# Ollama Cloud
# --------------------------------------------------------------------------- #
class TestOllamaCloudUnavailableReason(unittest.TestCase):
    def setUp(self):
        _silence_log()
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        self._orig_cloud_allowed = master_ai._cloud_allowed
        self._orig_inject = master_ai._inject_identity
        self._orig_urlopen = master_ai.urllib.request.urlopen
        self._orig_key_fn = master_ai._ollama_cloud_key
        self._orig_catalog = master_ai._ollama_cloud_model_catalog
        self._orig_circuits = dict(master_ai._ROUTING_CLOUD_CIRCUITS)

    def tearDown(self):
        master_ai._cloud_allowed = self._orig_cloud_allowed
        master_ai._inject_identity = self._orig_inject
        master_ai.urllib.request.urlopen = self._orig_urlopen
        master_ai._ollama_cloud_key = self._orig_key_fn
        master_ai._ollama_cloud_model_catalog = self._orig_catalog
        master_ai._ROUTING_CLOUD_CIRCUITS.clear()
        master_ai._ROUTING_CLOUD_CIRCUITS.update(self._orig_circuits)
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS.clear()
        except (AttributeError, ImportError):
            pass

    def _patch_common(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._ollama_cloud_key = lambda: "fake-ollama-key"
        master_ai._ollama_cloud_model_catalog = lambda: ["kimi-k2.7-code"]

    def _set_circuit(self, provider_key, reason, seconds):
        import time as _t

        master_ai._ROUTING_CLOUD_CIRCUITS[provider_key] = _t.time() + seconds
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS[provider_key] = str(reason)
        except (AttributeError, ImportError):
            pass

    def _fake_http_error(self, code, body=b"{}"):
        class _E(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__("https://ollama", code, "Err", {}, None)

            def read(self):
                return body

        return _E(code)

    def test_timeout_sets_reason(self):
        self._patch_common()

        def fake_urlopen(req, timeout=120):
            raise urllib.error.URLError(TimeoutError("timed out"))

        master_ai.urllib.request.urlopen = fake_urlopen
        result = master_ai._ask_ollama_cloud(
            [{"role": "user", "content": "hi"}], "kimi-k2.7-code", "test", timeout=120
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("timed out", reason.lower())

    def test_401_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(401)
        master_ai.urllib.request.urlopen = lambda req, timeout=120: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_ollama_cloud(
            [{"role": "user", "content": "hi"}], "kimi-k2.7-code", "test", timeout=120
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("401", reason)

    def test_429_sets_reason(self):
        self._patch_common()
        err = self._fake_http_error(429)
        master_ai.urllib.request.urlopen = lambda req, timeout=120: (
            _ for _ in ()
        ).throw(err)
        result = master_ai._ask_ollama_cloud(
            [{"role": "user", "content": "hi"}], "kimi-k2.7-code", "test", timeout=120
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("429", reason)

    def test_circuit_open_sets_reason(self):
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._ollama_cloud_key = lambda: "fake-ollama-key"
        master_ai._ollama_cloud_model_catalog = lambda: ["kimi-k2.7-code"]
        self._set_circuit("ollama-cloud/test", "rate limit", 30)
        result = master_ai._ask_ollama_cloud(
            [{"role": "user", "content": "hi"}], "kimi-k2.7-code", "test", timeout=120
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertTrue("paused" in reason.lower() or "cooldown" in reason.lower())

    def test_missing_key_sets_reason(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._inject_identity = lambda msgs: msgs
        master_ai._ollama_cloud_key = lambda: ""
        master_ai._ollama_cloud_model_catalog = lambda: ["kimi-k2.7-code"]
        result = master_ai._ask_ollama_cloud(
            [{"role": "user", "content": "hi"}], "kimi-k2.7-code", "test", timeout=120
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)


if __name__ == "__main__":
    unittest.main()
