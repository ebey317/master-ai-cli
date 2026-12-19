"""A pinned "<provider>::<model>" must reach the cloud, never local Ollama.

Oracle: the provider prefixes ask_cloud() documents and dispatches on
(nvidia, cerebras, groq, meta, qwen, ollama-cloud, opencode, opencode-go,
poolside, mimo, mimo-paygo, mimo-token-plan). Regression: before 2026-12-19
the router's own copy of that list lacked mimo::, so `--model
mimo::mimo-v2.6-flash` went to local Ollama and every headless reply was "".
"""

import pytest

import master_ai

PINS = [
    "nvidia::meta/llama-3.3-70b-instruct",
    "cerebras::gpt-oss-120b",
    "groq::llama-3.3-70b-versatile",
    "meta::llama-4",
    "qwen::qwen3-coder-plus",
    "ollama-cloud::glm-5.3-flash",
    "opencode::mimo-v2.6-flash-free",
    "opencode-go::kimi-k2",
    "poolside::malibu",
    "mimo::mimo-v2.6-flash",
    "mimo-paygo::mimo-v2.6-pro",
    "mimo-token-plan::mimo-v2.6-pro",
]


@pytest.mark.parametrize("pin", PINS)
def test_pinned_cloud_model_is_sent_to_the_cloud(monkeypatch, pin):
    calls = {"cloud": [], "local": 0}

    def fake_cloud(messages, provider=None, **_kw):
        calls["cloud"].append(provider)
        return "ready"

    def fake_local(*_a, **_kw):
        calls["local"] += 1
        return "local answer"

    monkeypatch.setattr(master_ai, "ask_cloud", fake_cloud)
    monkeypatch.setattr(master_ai, "ask_local", fake_local)
    monkeypatch.setattr(
        master_ai,
        "_call_with_hard_timeout",
        lambda f, *a, timeout=None, **k: f(*a, **k),
        raising=False,
    )

    text, _elapsed = master_ai.ask_model_router(
        [{"role": "user", "content": "Say ready."}], model=pin
    )

    assert calls["cloud"] == [pin]
    assert calls["local"] == 0
    assert text == "ready"


@pytest.mark.parametrize("pin", PINS)
def test_model_choice_keeps_a_cloud_pin_as_typed(pin):
    assert master_ai._resolve_model_choice(pin) == pin
