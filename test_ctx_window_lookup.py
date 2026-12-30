"""Sensei must know a pinned cloud model's real context window instead of
falling to the 60k-char floor (CTX:199% after four reads on muse-spark-1.3,
2026-12-16). Oracle: models.dev lists muse-spark-1.3 at 1,048,576 tokens."""

import json

import pytest

import master_ai
import routing


@pytest.fixture
def pin(monkeypatch):
    def _pin(model):
        monkeypatch.setattr(master_ai, "PINNED_MODEL", model, raising=False)
        monkeypatch.setattr(routing, "PINNED_MODEL", model)

    # Isolate from this machine's real OpenRouter cache (it lists the paid
    # nemotron-550b at 262k, which would beat the catalog fixture below) and
    # never start a network refresh from a test.
    monkeypatch.setattr(
        master_ai,
        "_OPENROUTER_MODELS_CACHE",
        pytest.importorskip("pathlib").Path("/nonexistent/openrouter.json"),
    )
    monkeypatch.setattr(
        master_ai, "_refresh_openrouter_catalog_in_background", lambda *a, **k: None
    )

    # No local ollama in tests: the /api/show probe must just fail.
    import urllib.request

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(OSError("no ollama")),
    )
    return _pin


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    data = {
        "meta": {"models": {"muse-spark-1.3": {"limit": {"context": 1048576}}}},
        "nvidia": {
            "models": {
                "nvidia/nemotron-3-ultra-550b-a55b": {"limit": {"context": 1000000}}
            }
        },
        "groq": {"models": {"some-groq-model": {"limit": {"context": 131072}}}},
        "other": {"models": {"some-groq-model": {"limit": {"context": 8192}}}},
    }
    f = tmp_path / "models_dev_cache.json"
    f.write_text(json.dumps(data))
    monkeypatch.setattr(master_ai, "_MODELS_DEV_CACHE", f)
    monkeypatch.setattr(master_ai, "_MODELS_DEV_INDEX", {"mtime": None, "by_id": {}})
    return f


def test_meta_muse_spark_gets_its_real_window(pin, catalog):
    pin("meta::muse-spark-1.3")
    tokens, _src = master_ai._active_model_context_tokens()
    assert tokens == 1048576
    chars, _t, _s = master_ai._context_watermark()
    assert chars > 1_000_000  # nowhere near the 60k floor


def test_meta_window_known_even_without_catalog(pin, monkeypatch, tmp_path):
    monkeypatch.setattr(master_ai, "_MODELS_DEV_CACHE", tmp_path / "missing.json")
    pin("meta::muse-spark-1.3")
    assert master_ai._active_model_context_tokens()[0] == 1048576


def test_nvidia_model_found_by_name_suffix(pin, catalog):
    pin("nvidia::nvidia/nemotron-3-ultra-550b-a55b")
    assert master_ai._active_model_context_tokens()[0] == 1000000


def test_pinned_provider_entry_wins_disagreement(pin, catalog):
    pin("groq::some-groq-model")
    assert master_ai._active_model_context_tokens()[0] == 131072


def test_truly_unknown_model_still_uses_floor(pin, catalog):
    pin("mystery::no-such-model-xyz")
    chars, tokens, src = master_ai._context_watermark()
    assert tokens is None and chars == master_ai.CONTEXT_WATERMARK_FLOOR
