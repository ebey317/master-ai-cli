"""2026-12-16: a key in the system should teach Sensei its model's real
context, compaction should start at 80% of that window, and the CTX field
should show a Hermes-style 10-cell bar. All cases call the real functions."""

import json

import pytest

import master_ai

# Fake value, assembled at runtime so secret scanners do not flag the test.
SECRET = "-".join(["sk", "ctx", "live", "secret", "9f7a3d21"])


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def provider_env(monkeypatch, tmp_path):
    """One configured provider key, a fake /models response, captured logs."""
    monkeypatch.setattr(master_ai, "KEYS", {"groq": SECRET}, raising=False)
    cache = tmp_path / "provider_ctx.json"
    monkeypatch.setattr(master_ai, "_PROVIDER_CONTEXT_CACHE", cache)
    monkeypatch.setattr(master_ai, "_PROVIDER_CONTEXT_ASKED", set())
    monkeypatch.setattr(master_ai, "_MODELS_DEV_CACHE", tmp_path / "no-catalog.json")
    monkeypatch.setattr(master_ai, "_MODELS_DEV_INDEX", {"mtime": None, "by_id": {}})
    monkeypatch.setattr(master_ai, "_OPENROUTER_MODELS_CACHE", tmp_path / "no-or.json")
    monkeypatch.setattr(
        master_ai, "_refresh_openrouter_catalog_in_background", lambda: None
    )
    logs = []
    monkeypatch.setattr(master_ai, "log", logs.append)
    captured = {}

    def fake_urlopen(req, timeout=None):
        if "11434" in req.full_url:  # no local ollama in tests
            raise OSError("no ollama")
        captured["calls"] = captured.get("calls", 0) + 1
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["timeout"] = timeout
        return _FakeResponse(
            {
                "data": [
                    {"id": "small", "context_window": 8192},
                    {"id": "muse-spark-2.0", "context_length": 262144},
                    {"id": "third", "max_model_len": 32768},
                ]
            }
        )

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return {"cache": cache, "logs": logs, "captured": captured}


def test_unknown_model_resolved_from_fake_provider_models_response(
    provider_env, monkeypatch
):
    monkeypatch.setattr(
        master_ai, "PINNED_MODEL", "groq::muse-spark-2.0", raising=False
    )
    refreshes = []
    monkeypatch.setattr(
        master_ai,
        "_refresh_provider_context_in_background",
        lambda *a: refreshes.append(a),
    )

    # First lookup cannot block: it stays unknown and only schedules a probe.
    assert master_ai._active_model_context_tokens() == (None, "unknown")
    assert len(refreshes) == 1

    # The real probe asks the key-owning provider once and reads its reply.
    hit = master_ai._probe_provider_context(
        "groq::muse-spark-2.0", "muse-spark-2.0", "groq"
    )
    assert hit["tokens"] == 262144
    assert hit["source"].startswith("provider:groq:")
    captured = provider_env["captured"]
    assert captured["url"] == "https://api.groq.com/openai/v1/models"
    assert captured["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert captured["timeout"] <= 3

    # Cached per model on disk; the next real lookup resolves with no request.
    saved = json.loads(provider_env["cache"].read_text())
    assert saved["groq::muse-spark-2.0"]["tokens"] == 262144
    calls = captured["calls"]
    assert master_ai._active_model_context_tokens()[0] == 262144
    assert captured["calls"] == calls


def test_key_never_appears_in_logs_or_cache(provider_env):
    provider_env["logs"].clear()
    hit = master_ai._probe_provider_context(
        "groq::muse-spark-2.0", "muse-spark-2.0", "groq"
    )
    assert hit["tokens"] == 262144
    assert provider_env["logs"]  # the success path really did log
    blob = "\n".join(provider_env["logs"]) + provider_env["cache"].read_text()
    assert SECRET not in blob


def test_failure_log_does_not_echo_key_or_exception_body(provider_env, monkeypatch):
    import urllib.request

    def boom(req, timeout=None):
        raise OSError(f"401 unauthorized for key {SECRET}")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    provider_env["logs"].clear()
    assert (
        master_ai._probe_provider_context(
            "groq::another-model", "another-model", "groq"
        )
        is None
    )
    assert provider_env["logs"] == ["PROVIDER_CONTEXT_LOOKUP_FAILED: provider=groq"]
    assert SECRET not in "\n".join(provider_env["logs"])


def test_compaction_triggers_at_85_percent_not_95(monkeypatch):
    # Lijah, 2026-12-24: compact at 85% of the model's real window.
    assert pytest.approx(0.85) == master_ai.COMPACT_AT_RATIO
    assert pytest.approx(0.95) == master_ai.CONTEXT_FILL_RATIO
    assert master_ai._compaction_limit_tokens(100_000) == 85_000
    assert not master_ai._compaction_due(80_000, 100_000)
    assert not master_ai._compaction_due(84_999, 100_000)
    assert master_ai._compaction_due(85_000, 100_000)

    # Char fallback scales the same way (watermark chars are built at 0.95).
    assert master_ai._compaction_limit_chars(380_000) == 340_000
    assert not master_ai._compaction_due(
        None, 100_000, chars_used=339_999, watermark_chars=380_000
    )
    assert master_ai._compaction_due(
        None, 100_000, chars_used=340_000, watermark_chars=380_000
    )

    # One named constant, overridable in the field.
    monkeypatch.setattr(master_ai, "COMPACT_AT_RATIO", 0.5)
    assert master_ai._compaction_limit_tokens(100_000) == 50_000
    assert master_ai._compaction_due(50_000, 100_000)
    assert not master_ai._compaction_due(49_999, 100_000)


def test_meter_text_renders_ten_cell_bar_of_real_window(monkeypatch, tmp_path):
    assert master_ai._ctx_meter(29) == "[███░░░░░░░] 29%"
    assert master_ai._ctx_meter(80) == "[████████░░] 80%"
    assert master_ai._ctx_meter(0) == "[░░░░░░░░░░] 0%"

    class _App:
        def __init__(self):
            self.parts = None

        def set_status(self, parts):
            self.parts = parts

    app = _App()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app, raising=False)
    monkeypatch.setattr(master_ai, "MEMORY_FILE", tmp_path / "MEMORY.md", raising=False)
    monkeypatch.setattr(master_ai, "active_task_count", lambda: 0)
    monkeypatch.setattr(
        master_ai, "_context_watermark", lambda: (360_000, 100_000, "fake")
    )
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "fake-model", raising=False)
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda: "auto")
    monkeypatch.setattr(master_ai, "ACTIVE_PROJECT", "", raising=False)
    monkeypatch.setattr(master_ai, "ACTIVE_TASK", "", raising=False)

    def ctx_text():
        return next(
            "".join(text for _tag, text in field)
            for field in app.parts
            if any(tag == "ctx" for tag, _text in field)
        )

    monkeypatch.setattr(master_ai, "_real_ctx_tokens_for_active_model", lambda: 29_000)
    master_ai.draw_status_bar([{"content": "x"}])
    assert ctx_text() == "[███░░░░░░░] 29%"

    # 80% on the meter equals the compaction point, not 80% of a 95% budget.
    monkeypatch.setattr(master_ai, "_real_ctx_tokens_for_active_model", lambda: 80_000)
    master_ai.draw_status_bar([{"content": "x"}])
    assert ctx_text() == "[████████░░] 80%"


def test_estimated_meter_is_share_of_the_window_and_reads_85_at_compaction(
    monkeypatch, tmp_path
):
    """Without a real token count the meter estimates from characters. It must
    mean what the real-token meter means: share of the model's window. Before
    2026-12-24 it divided by the compaction point instead, so a chat filling
    half the window read 59%, not 50%."""

    class _App:
        def __init__(self):
            self.parts = None

        def set_status(self, parts):
            self.parts = parts

    app = _App()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app, raising=False)
    monkeypatch.setattr(master_ai, "MEMORY_FILE", tmp_path / "MEMORY.md", raising=False)
    monkeypatch.setattr(master_ai, "active_task_count", lambda: 0)
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "fake-model", raising=False)
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda: "auto")
    monkeypatch.setattr(master_ai, "ACTIVE_PROJECT", "", raising=False)
    monkeypatch.setattr(master_ai, "ACTIVE_TASK", "", raising=False)
    # A 100k-token window, its chars built the way _context_watermark builds
    # them: 100_000 tokens x 0.95 fill x 3.6 chars per token = 342_000.
    monkeypatch.setattr(
        master_ai, "_context_watermark", lambda: (342_000, 100_000, "fake")
    )
    monkeypatch.setattr(master_ai, "_real_ctx_tokens_for_active_model", lambda: None)

    def ctx_text():
        return next(
            "".join(text for _tag, text in field)
            for field in app.parts
            if any(tag == "ctx" for tag, _text in field)
        )

    # Half the window: 50_000 tokens x 3.6 chars = 180_000 chars.
    master_ai.draw_status_bar([{"content": "x" * 180_000}])
    assert ctx_text().endswith(" 50%")

    # Where compaction fires, the meter reads 85%.
    at_compaction = master_ai._compaction_limit_chars(342_000)
    assert master_ai._compaction_due(
        None, 100_000, chars_used=at_compaction, watermark_chars=342_000
    )
    master_ai.draw_status_bar([{"content": "x" * at_compaction}])
    assert ctx_text().endswith(" 85%")
