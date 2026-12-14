"""Images must actually reach a vision model; never answered blind."""

import io
import json

import master_ai


def test_image_path_in_plain_message_is_found(tmp_path):
    img = tmp_path / "shot one.png"  # space in name is not matched; use a clean one
    clean = tmp_path / "shot.png"
    clean.write_bytes(b"\x89PNG")
    img.write_bytes(b"\x89PNG")
    assert master_ai._image_in_text(f"what is in {clean} please") == str(clean)
    assert master_ai._image_in_text(f"'{clean}'.") == str(clean)


def test_missing_or_non_image_path_is_ignored(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("x")
    assert master_ai._image_in_text(f"read {txt}") is None
    assert master_ai._image_in_text(f"look at {tmp_path}/nope.png") is None
    assert master_ai._image_in_text("no path here") is None


def test_look_at_my_screen_phrases():
    rx = master_ai._LOOK_AT_SCREEN_RE
    assert rx.search("can you look at my screen?")
    assert rx.search("what's on the screen right now")
    assert rx.search("read this screenshot")
    assert not rx.search("the screen door is broken, fix the hinge script")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_urlopen(answers, seen):
    def fake(req, timeout=0):
        body = json.loads(req.data)
        seen.append(body)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return _Resp(json.dumps({"choices": [{"message": {"content": a}}]}).encode())

    return fake


def test_cloud_vision_sends_the_image_and_returns_text(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNGdata")
    seen = []
    monkeypatch.setitem(master_ai.KEYS, "openrouter", "k")
    monkeypatch.setattr(
        master_ai.urllib.request, "urlopen", _fake_urlopen(["a red card"], seen)
    )
    out = master_ai.ask_cloud_vision(
        [{"role": "user", "content": "what is it"}], str(img)
    )
    assert out == "a red card"
    parts = seen[0]["messages"][-1]["content"]
    assert parts[0] == {"type": "text", "text": "what is it"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_cloud_vision_falls_to_next_model_then_gives_up(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    seen = []
    monkeypatch.setitem(master_ai.KEYS, "openrouter", "k")
    monkeypatch.setattr(
        master_ai.urllib.request,
        "urlopen",
        _fake_urlopen([OSError("429"), "second model read it"], seen),
    )
    msgs = [{"role": "user", "content": "q"}]
    assert master_ai.ask_cloud_vision(msgs, str(img)) == "second model read it"
    assert seen[0]["model"] != seen[1]["model"]
    seen.clear()
    monkeypatch.setattr(
        master_ai.urllib.request,
        "urlopen",
        _fake_urlopen([OSError("a"), OSError("b"), OSError("c")], seen),
    )
    assert master_ai.ask_cloud_vision(msgs, str(img)) is None


def test_cloud_vision_refuses_non_free_models(monkeypatch):
    monkeypatch.setenv("MASTER_AI_VISION_MODELS", "paid/model, good/one:free")
    assert master_ai._vision_models() == ["good/one:free"]


def test_cloud_vision_without_key_or_image_is_none(tmp_path, monkeypatch):
    monkeypatch.setitem(master_ai.KEYS, "openrouter", "")
    assert (
        master_ai.ask_cloud_vision([{"role": "user", "content": "q"}], "x.png") is None
    )
