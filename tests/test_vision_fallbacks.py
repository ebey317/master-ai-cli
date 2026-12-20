"""Vision must not die on a retired model or a missing OpenRouter lane."""

import io
import json
import urllib.error

import capability_models
import master_ai


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_retired_ollama_model_is_replaced_by_the_named_successor(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout=0):
        model = json.loads(req.data)["model"]
        seen.append(model)
        if model == "old-vision:cloud":
            raise urllib.error.HTTPError(
                req.full_url,
                410,
                "Gone",
                {},
                io.BytesIO(
                    b'{"error":"old-vision was retired on July 31, 2026. '
                    b'Try new-vision:cloud. (ref: x)"}'
                ),
            )
        return _Resp(
            json.dumps({"message": {"content": "A terminal window."}}).encode()
        )

    monkeypatch.setattr(master_ai.urllib.request, "urlopen", fake_urlopen)
    # The starting model comes from Ollama's own list (found, never typed in).
    monkeypatch.setattr(master_ai, "_OLLAMA_VISION_MODELS", [])
    monkeypatch.setattr(
        capability_models, "find", lambda cap, provider, **kw: ["old-vision:cloud"]
    )
    monkeypatch.delenv("MASTER_AI_OLLAMA_VISION_MODELS", raising=False)
    out = master_ai._ollama_vision(
        [{"role": "user", "content": "what is this?"}], b"png"
    )
    assert out == "A terminal window."
    assert seen == ["old-vision:cloud", "new-vision:cloud"]
    assert master_ai._OLLAMA_VISION_MODELS[0] == "new-vision:cloud"


def test_openrouter_failures_fall_through_to_ollama_vision(monkeypatch, tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(b"png")

    def fake_urlopen(req, timeout=0):
        if "openrouter" in req.full_url:
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many", {}, io.BytesIO(b"")
            )
        return _Resp(json.dumps({"message": {"content": "A code editor."}}).encode())

    monkeypatch.setattr(master_ai.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setitem(master_ai.KEYS, "openrouter", "x")
    monkeypatch.setattr(master_ai, "_OLLAMA_VISION_MODELS", [])
    monkeypatch.setattr(
        capability_models,
        "find",
        lambda cap, provider, **kw: (
            ["zz-vision:free"] if provider == "openrouter" else ["zz-eyes:cloud"]
        ),
    )
    assert (
        master_ai.ask_cloud_vision([{"role": "user", "content": "?"}], str(img))
        == "A code editor."
    )
