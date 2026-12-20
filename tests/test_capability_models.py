"""Capability finder: models are FOUND from a provider's live list, never named.
Oracle: each provider's own published list format (OpenRouter architecture
modalities / pricing / expiration_date, Ollama /api/show capabilities, Gemini
supportedGenerationMethods) and Lijah's rule of no hard-coded model names.
Every model id below is invented, so a typed-in list could never pass."""

import json

import pytest

import capability_models as cm

NOW = 1_800_000_000.0  # 2027-01-15


def _or(mid, inp, out, prompt="0", completion="0", created=1, ctx=1000, expires=None):
    return {
        "id": mid,
        "created": created,
        "context_length": ctx,
        "expiration_date": expires,
        "pricing": {"prompt": prompt, "completion": completion},
        "architecture": {"input_modalities": inp, "output_modalities": out},
    }


OPENROUTER = {
    "data": [
        _or("zz/seer-old:free", ["text", "image"], ["text"], created=10),
        _or("zz/seer-new:free", ["text", "image"], ["text"], created=99),
        _or(
            "zz/seer-paid",
            ["text", "image"],
            ["text"],
            prompt="0.001",
            completion="0.002",
            created=50,
        ),
        _or("zz/words-only:free", ["text"], ["text"], created=70),
        _or(
            "zz/painter", ["text"], ["text", "image"], prompt="0.01", completion="0.01"
        ),
        _or(
            "zz/router",
            ["text", "image"],
            ["text", "image"],
            prompt="-1",
            completion="-1",
        ),
        _or(
            "zz/seer-retired:free",
            ["text", "image"],
            ["text"],
            created=200,
            expires="2026-12-31",
        ),
        _or("zz/image-only-out:free", ["text"], ["image"], created=60),
    ]
}


def fake_fetch(table):
    calls = []

    def fetch(url, headers=None, data=None, timeout=20):
        calls.append((url, data))
        for needle, body in table.items():
            if needle in url:
                if callable(body):
                    return body(data)
                return body
        return None

    fetch.calls = calls
    return fetch


@pytest.fixture
def cache(tmp_path):
    return tmp_path / "caps.json"


def test_vision_is_found_newest_first_and_skips_text_only_routers_and_retired(cache):
    got = cm.find(
        "vision",
        "openrouter",
        fetch=fake_fetch({"openrouter.ai": OPENROUTER}),
        now=NOW,
        cache_path=cache,
    )
    assert got == ["zz/seer-new:free", "zz/seer-paid", "zz/seer-old:free"]


def test_free_only_drops_priced_models(cache):
    got = cm.find(
        "vision",
        "openrouter",
        free_only=True,
        fetch=fake_fetch({"openrouter.ai": OPENROUTER}),
        now=NOW,
        cache_path=cache,
    )
    assert got == ["zz/seer-new:free", "zz/seer-old:free"]


def test_image_generation_means_a_model_that_outputs_images(cache):
    got = cm.find(
        "image-generation",
        "openrouter",
        fetch=fake_fetch({"openrouter.ai": OPENROUTER}),
        now=NOW,
        cache_path=cache,
    )
    assert set(got) == {"zz/painter", "zz/image-only-out:free"}
    assert "zz/router" not in got


def test_ollama_vision_comes_from_what_ollama_says_each_model_can_do(cache):
    def show(data):
        name = json.loads(data)["model"]
        return {
            "capabilities": ["completion", "vision"]
            if name == "zz-eyes:cloud"
            else ["completion"]
        }

    fetch = fake_fetch(
        {
            "/api/tags": {
                "models": [{"name": "zz-eyes:cloud"}, {"name": "zz-text:latest"}]
            },
            "/api/show": show,
        }
    )
    got = cm.find(
        "vision",
        "ollama",
        base_url="http://x:1",
        fetch=fetch,
        now=NOW,
        cache_path=cache,
    )
    assert got == ["zz-eyes:cloud"]


def test_gemini_needs_a_key_and_skips_non_chat_models(cache):
    body = {
        "models": [
            {
                "name": "models/gemini-zz-2",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-zz-9",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-embedding-zz",
                "supportedGenerationMethods": ["embedContent"],
            },
            {
                "name": "models/gemini-zz-tts",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/other-zz",
                "supportedGenerationMethods": ["generateContent"],
            },
        ]
    }
    fetch = fake_fetch({"generativelanguage": body})
    assert (
        cm.find("vision", "gemini", keys={}, fetch=fetch, now=NOW, cache_path=cache)
        == []
    )
    assert fetch.calls == []  # no key, no request
    got = cm.find(
        "vision", "gemini", keys={"gemini": "k"}, fetch=fetch, now=NOW, cache_path=cache
    )
    assert got == ["gemini-zz-9", "gemini-zz-2"]


def test_a_second_ask_inside_six_hours_uses_the_cache(cache):
    fetch = fake_fetch({"openrouter.ai": OPENROUTER})
    cm.find("vision", "openrouter", fetch=fetch, now=NOW, cache_path=cache)
    cm.find("vision", "openrouter", fetch=fetch, now=NOW + 3600, cache_path=cache)
    assert len(fetch.calls) == 1
    cm.find(
        "vision", "openrouter", fetch=fetch, now=NOW + cm.TTL_S + 1, cache_path=cache
    )
    assert len(fetch.calls) == 2


def test_when_the_provider_cannot_be_reached_the_last_real_answer_is_used(cache):
    cm.find(
        "vision",
        "openrouter",
        free_only=True,
        fetch=fake_fetch({"openrouter.ai": OPENROUTER}),
        now=NOW,
        cache_path=cache,
    )
    down = fake_fetch({})  # every request fails
    later = NOW + cm.TTL_S + 5
    assert cm.find(
        "vision", "openrouter", free_only=True, fetch=down, now=later, cache_path=cache
    ) == [
        "zz/seer-new:free",
        "zz/seer-old:free",
    ]


def test_unreachable_with_nothing_cached_is_empty_not_a_made_up_name(cache):
    assert (
        cm.find("vision", "openrouter", fetch=fake_fetch({}), now=NOW, cache_path=cache)
        == []
    )


def test_unknown_capability_or_provider_is_refused(cache):
    with pytest.raises(ValueError):
        cm.find("teleportation", "openrouter", cache_path=cache)
    with pytest.raises(ValueError):
        cm.find("vision", "nowhere", fetch=fake_fetch({}), cache_path=cache)


def test_the_capabilities_command_prints_what_was_found_and_no_typed_names(
    monkeypatch, capsys
):
    import master_ai

    def fake_find(cap, provider, **kw):
        if cap == "vision" and provider == "openrouter" and kw.get("free_only"):
            return ["zz/a:free", "zz/b:free", "zz/c:free", "zz/d:free"]
        if cap == "vision" and provider == "ollama":
            return ["zz-local:latest"]
        return []

    monkeypatch.setattr(cm, "find", fake_find)
    master_ai._handle_capabilities(["vision"])
    out = capsys.readouterr().out
    assert (
        "OpenRouter, free" in out
        and "4 found" in out
        and "zz/a:free" in out
        and "+1 more" in out
    )
    assert "Ollama, this machine" in out and "zz-local:latest" in out
    assert "Gemini" not in out  # nothing found there, so no line


def test_the_capabilities_command_says_plainly_when_nothing_is_found(
    monkeypatch, capsys
):
    import master_ai

    monkeypatch.setattr(cm, "find", lambda cap, provider, **kw: [])
    master_ai._handle_capabilities(["image-generation"])
    assert "none found" in capsys.readouterr().out


def test_the_capabilities_command_refuses_an_unknown_name(monkeypatch, capsys):
    import master_ai

    monkeypatch.setattr(cm, "find", lambda *a, **k: pytest.fail("must not search"))
    master_ai._handle_capabilities(["teleportation"])
    assert "unknown capability" in capsys.readouterr().out


def _or_think(mid, params, created=1, ctx=1000, prompt="0", completion="0"):
    row = _or(mid, ["text"], ["text"], prompt, completion, created, ctx)
    row["supported_parameters"] = params
    return row


REASONERS = {
    "data": [
        _or_think(
            "zz/thinker-small:free", ["reasoning", "tools"], created=90, ctx=8000
        ),
        _or_think("zz/thinker-big:free", ["reasoning"], created=10, ctx=200000),
        _or_think(
            "zz/thinker-paid", ["reasoning"], created=50, ctx=300000, prompt="0.1"
        ),
        _or_think(
            "zz/plain-talker:free", ["tools", "max_tokens"], created=99, ctx=999999
        ),
        _or_think("zz/no-params:free", None, created=95, ctx=999999),
    ]
}


def test_reasoning_means_the_provider_lists_the_reasoning_parameter_biggest_window_first(
    cache,
):
    got = cm.find(
        "reasoning",
        "openrouter",
        fetch=fake_fetch({"openrouter.ai": REASONERS}),
        now=NOW,
        cache_path=cache,
    )
    # Models that do not list "reasoning" never appear, whatever their size;
    # of the rest the largest context window comes first.
    assert got == ["zz/thinker-paid", "zz/thinker-big:free", "zz/thinker-small:free"]


def test_reasoning_free_only_drops_priced_models(cache):
    got = cm.find(
        "reasoning",
        "openrouter",
        free_only=True,
        fetch=fake_fetch({"openrouter.ai": REASONERS}),
        now=NOW,
        cache_path=cache,
    )
    assert got == ["zz/thinker-big:free", "zz/thinker-small:free"]


def test_ollama_reasoning_comes_from_the_thinking_capability(cache):
    def show(data):
        name = json.loads(data)["model"]
        return {
            "capabilities": ["completion", "thinking"]
            if name == "zz-mind:cloud"
            else ["completion", "vision"]
        }

    fetch = fake_fetch(
        {
            "/api/tags": {
                "models": [{"name": "zz-mind:cloud"}, {"name": "zz-eyes:latest"}]
            },
            "/api/show": show,
        }
    )
    got = cm.find(
        "reasoning",
        "ollama",
        base_url="http://x:1",
        fetch=fetch,
        now=NOW,
        cache_path=cache,
    )
    assert got == ["zz-mind:cloud"]
