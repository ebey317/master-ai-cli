#!/usr/bin/env python3
"""2026-12-16: Sensei printed "Pinned model unavailable: meta::muse-spark-1.3
— Did not answer (maxed out, rate-limited, or erroring.)" when the real cause
was a 90s timeout, followed by retries skipped because the provider was paused
(circuit open).  Lijah thought his Meta credit ran out.

These tests pin that _ask_meta carries the *actual* reason through
_LAST_CLOUD_ERROR to the printed notice — timeout duration, HTTP status
codes, and circuit-open remaining time — instead of the generic three-way
guess.

Mirrors test_opencode_cloud_error_surfacing.py's monkeypatch style — no real
network calls, no shell commands."""

import io
import os
import sys
import unittest
import urllib.error
from contextlib import redirect_stdout

os.environ["SENSEI_TUI"] = "0"
sys.path.insert(0, os.path.dirname(__file__))

import master_ai  # noqa: E402


def _silence_log():
    master_ai.log = lambda *a, **k: None


class TestMetaUnavailableReason(unittest.TestCase):
    """Each test simulates one failure mode inside _ask_meta and checks that
    _LAST_CLOUD_ERROR carries the specific reason, not the generic guess."""

    def setUp(self):
        _silence_log()
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        self._orig_cloud_allowed = master_ai._cloud_allowed
        self._orig_key_fn = master_ai._meta_key
        self._orig_inject = master_ai._inject_identity
        self._orig_urlopen = master_ai.urllib.request.urlopen
        self._orig_circuits = dict(master_ai._ROUTING_CLOUD_CIRCUITS)
        # Clear circuit reasons if the new infrastructure exists
        try:
            import routing

            self._orig_reasons = dict(routing._CLOUD_CIRCUIT_REASONS)
            routing._CLOUD_CIRCUIT_REASONS.clear()
        except (AttributeError, ImportError):
            self._orig_reasons = {}

    def tearDown(self):
        master_ai._cloud_allowed = self._orig_cloud_allowed
        master_ai._meta_key = self._orig_key_fn
        master_ai._inject_identity = self._orig_inject
        master_ai.urllib.request.urlopen = self._orig_urlopen
        master_ai._ROUTING_CLOUD_CIRCUITS.clear()
        master_ai._ROUTING_CLOUD_CIRCUITS.update(self._orig_circuits)
        master_ai.__dict__.pop("_LAST_CLOUD_ERROR", None)
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS.clear()
            routing._CLOUD_CIRCUIT_REASONS.update(self._orig_reasons)
        except (AttributeError, ImportError):
            pass

    # --- helpers ----------------------------------------------------------
    def _patch_common(self):
        """Bypass the circuit check and inject identity so _ask_meta reaches
        the network call."""
        master_ai._cloud_allowed = lambda *_: True
        master_ai._meta_key = lambda: "fake-meta-key"
        master_ai._inject_identity = lambda msgs: msgs

    def _set_circuit(self, provider_key, reason, seconds):
        """Trip the circuit the way _cloud_trip would, including the reason
        store if the new infrastructure is present."""
        import time as _t

        master_ai._ROUTING_CLOUD_CIRCUITS[provider_key] = _t.time() + seconds
        try:
            import routing

            routing._CLOUD_CIRCUIT_REASONS[provider_key] = str(reason)
        except (AttributeError, ImportError):
            pass

    # --- timeout ----------------------------------------------------------
    def test_timeout_sets_specific_reason_with_duration(self):
        """Today's live case: Meta timed out after 240s but the warning said
        'maxed out, rate-limited, or erroring' — no mention of timeout."""
        self._patch_common()

        def fake_urlopen(req, timeout=240):
            raise urllib.error.URLError(TimeoutError("timed out"))

        master_ai.urllib.request.urlopen = fake_urlopen

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(
            reason,
            "a timeout must leave a reason, not just a log line",
        )
        self.assertIn("timed out", reason.lower())
        self.assertIn("240", reason, "the timeout duration must appear in the reason")

    # --- circuit open (the retry case) -----------------------------------
    def test_open_circuit_sets_reason_with_remaining_time(self):
        """The retry after the timeout hits an open circuit and the warning
        should say 'paused after an earlier timeout, retrying in Ns' — not
        the generic guess."""
        master_ai._meta_key = lambda: "fake-meta-key"
        master_ai._inject_identity = lambda msgs: msgs
        self._set_circuit("meta/muse", "timeout", 25)

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(
            reason,
            "an open circuit must leave a reason explaining the pause",
        )
        # Must mention it's a pause/cooldown and the remaining time
        self.assertTrue(
            "paused" in reason.lower() or "cooldown" in reason.lower(),
            f"reason must say 'paused' or 'cooldown': {reason}",
        )
        # Must mention the original cause (timeout)
        self.assertIn(
            "timeout", reason.lower(), f"reason must carry the original cause: {reason}"
        )

    def test_open_circuit_includes_retry_seconds(self):
        """The remaining seconds must be a number in the reason."""
        master_ai._meta_key = lambda: "fake-meta-key"
        master_ai._inject_identity = lambda msgs: msgs
        self._set_circuit("meta/muse", "rate limit", 30)

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        # Should contain a number followed by 's'
        self.assertRegex(
            reason,
            r"\d+\s*s",
            f"reason must include remaining seconds: {reason}",
        )

    # --- HTTP error codes --------------------------------------------------
    def test_401_sets_key_rejected_reason(self):
        self._patch_common()

        class FakeHTTPError(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__("https://api.meta.ai", code, "Unauthorized", {}, None)

            def read(self):
                return b'{"error": "invalid key"}'

        def fake_urlopen(req, timeout=240):
            raise FakeHTTPError(401)

        master_ai.urllib.request.urlopen = fake_urlopen

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("401", reason)

    def test_403_sets_model_not_allowed_reason(self):
        self._patch_common()

        class FakeHTTPError(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__("https://api.meta.ai", code, "Forbidden", {}, None)

            def read(self):
                return b'{"error": "model not allowed"}'

        def fake_urlopen(req, timeout=240):
            raise FakeHTTPError(403)

        master_ai.urllib.request.urlopen = fake_urlopen

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("403", reason)

    def test_429_sets_rate_limited_reason(self):
        self._patch_common()

        class FakeHTTPError(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__(
                    "https://api.meta.ai", code, "Too Many Requests", {}, None
                )

            def read(self):
                return b'{"error": "rate limited"}'

        def fake_urlopen(req, timeout=240):
            raise FakeHTTPError(429)

        master_ai.urllib.request.urlopen = fake_urlopen

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("429", reason)

    def test_503_sets_server_error_reason(self):
        self._patch_common()

        class FakeHTTPError(urllib.error.HTTPError):
            def __init__(self, code):
                self.code = code
                self.fp = None
                self.filename = ""
                self.hdrs = {}
                self.msg = ""
                super().__init__(
                    "https://api.meta.ai", code, "Service Unavailable", {}, None
                )

            def read(self):
                return b'{"error": "server error"}'

        def fake_urlopen(req, timeout=240):
            raise FakeHTTPError(503)

        master_ai.urllib.request.urlopen = fake_urlopen

        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason)
        self.assertIn("503", reason)

    # --- notice surfacing --------------------------------------------------
    def test_notice_surfaces_timeout_reason(self):
        """The printed notice must show the real reason, not the generic
        three-way guess."""
        master_ai.__dict__["_LAST_CLOUD_ERROR"] = "meta/muse: timed out after 240s"
        buf = io.StringIO()
        with redirect_stdout(buf):
            master_ai._notice_pinned_falling_back(
                "meta::muse-spark-1.3", ["opencode", "ollama"]
            )
        printed = buf.getvalue()
        self.assertIn(
            "timed out", printed, "the real reason must reach the printed notice"
        )
        self.assertIn("240", printed)
        self.assertIsNone(
            master_ai.__dict__.get("_LAST_CLOUD_ERROR"),
            "a consumed reason must not leak into the next notice",
        )

    def test_notice_surfaces_circuit_open_reason(self):
        master_ai.__dict__["_LAST_CLOUD_ERROR"] = (
            "meta/muse: paused after an earlier timeout, retrying in 25s"
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            master_ai._notice_pinned_falling_back(
                "meta::muse-spark-1.3", ["opencode", "ollama"]
            )
        printed = buf.getvalue()
        self.assertIn("paused", printed)
        self.assertIn("25s", printed)
        self.assertIn("timeout", printed)

    # --- missing key -------------------------------------------------------
    def test_missing_key_sets_specific_reason(self):
        master_ai._cloud_allowed = lambda *_: True
        master_ai._meta_key = lambda: ""
        result = master_ai._ask_meta(
            [{"role": "user", "content": "hi"}], "muse-spark-1.3", "muse", timeout=240
        )
        self.assertIsNone(result)
        reason = master_ai.__dict__.get("_LAST_CLOUD_ERROR")
        self.assertIsNotNone(reason, "a missing key must leave a reason")


if __name__ == "__main__":
    unittest.main()
