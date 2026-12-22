"""Regressions from 2026-12-13: Pupil said "Cloud providers are unavailable"
while Ollama Cloud was healthy. Three separate causes, one test each."""

import os
import sys
import time
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import master_ai as m  # noqa: E402
import stt_server  # noqa: E402


# 1. A lane loaded before a model switch must not keep the old pin.
@pytest.mark.parametrize(
    "saved, expected",
    [
        ("nvidia/nemotron-3-ultra\n", "nvidia/nemotron-3-ultra"),
        ("", None),
        ("auto", None),
        ("AUTO\n", None),
    ],
)
def test_saved_pin_follows_the_picker_file(tmp_path, saved, expected):
    pin_file = tmp_path / "active_model"
    pin_file.write_text(saved)
    lane = types.SimpleNamespace(ACTIVE_MODEL_FILE=pin_file)
    assert stt_server._saved_pin(lane, "opencode-go::stale") == expected


def test_saved_pin_missing_file_means_auto(tmp_path):
    lane = types.SimpleNamespace(ACTIVE_MODEL_FILE=tmp_path / "nope")
    assert stt_server._saved_pin(lane, "opencode-go::stale") is None


# 2. The server must import its helpers from its own checkout, not from
#    whatever ~/scripts links to.
def test_scripts_on_path_resolves_symlinked_server(tmp_path, monkeypatch):
    real_dir = tmp_path / "checkout"
    real_dir.mkdir()
    (real_dir / "stt_server.py").write_text("")
    link_dir = tmp_path / "scripts"
    link_dir.mkdir()
    (link_dir / "stt_server.py").symlink_to(real_dir / "stt_server.py")
    monkeypatch.setattr(stt_server, "__file__", str(link_dir / "stt_server.py"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert stt_server._scripts_on_path() == str(real_dir)
    assert sys.path[0] == str(real_dir)


# 3. One hung backup must not spend the whole turn budget.
def test_hung_backup_does_not_starve_the_next_one(monkeypatch):
    monkeypatch.setattr(m, "_CLOUD_TURN_BUDGET_S", 6.0)
    monkeypatch.setattr(m, "_CLOUD_HOP_CAP_S", 1.0)
    monkeypatch.setattr(m, "log", lambda *a, **k: None)
    monkeypatch.setattr(
        m, "_check_cloud_send_allowed", lambda: (True, ""), raising=False
    )
    monkeypatch.setattr(m, "_lane_rank", lambda order: list(order))
    monkeypatch.setattr(m, "_lane_drop_dead", lambda order: list(order))
    monkeypatch.setattr(m, "_lane_note", lambda *a, **k: None)
    monkeypatch.setattr(m, "_load_fallback_order", lambda: ["nvidia", "ollama-cloud"])
    monkeypatch.setattr(m, "_ask_opencode_go", lambda *a, **k: None)  # pin: 429

    def hangs(*_a, **_k):
        time.sleep(30)

    monkeypatch.setattr(m, "ask_cloud_nvidia", hangs)
    monkeypatch.setattr(m, "_ask_ollama_cloud", lambda *a, **k: "ollama answered")

    start = time.time()
    reply = m.ask_cloud(
        [{"role": "user", "content": "hi"}], "opencode-go::deepseek-v4-pro"
    )
    assert reply == "ollama answered"
    assert time.time() - start < 6


# 4. The reply label must name the model that answered, not the one asked for.
def test_label_names_the_backup_that_answered(monkeypatch):
    monkeypatch.setattr(m, "_CLOUD_TURN_BUDGET_S", 6.0)
    monkeypatch.setattr(m, "log", lambda *a, **k: None)
    monkeypatch.setattr(
        m, "_check_cloud_send_allowed", lambda: (True, ""), raising=False
    )
    monkeypatch.setattr(m, "_lane_rank", lambda order: list(order))
    monkeypatch.setattr(m, "_lane_drop_dead", lambda order: list(order))
    monkeypatch.setattr(m, "_lane_note", lambda *a, **k: None)
    monkeypatch.setattr(m, "_load_fallback_order", lambda: ["ollama-cloud"])
    monkeypatch.setattr(m, "_ask_opencode_go", lambda *a, **k: None)  # pin: 429
    monkeypatch.setattr(m, "_ask_ollama_cloud", lambda *a, **k: "kimi answered")

    m._LAST_CLOUD_SLUG = "deepseek-r1"  # left over from an earlier turn
    stt_server._clear_answered_model(m)
    assert (
        m.ask_cloud([{"role": "user", "content": "hi"}], "opencode-go::deepseek-v4-pro")
        == "kimi answered"
    )
    label = stt_server._answered_model(m, "deepseek-r1")
    assert label not in ("deepseek-r1", "master-ai", "")
    assert "deepseek-v4-pro" not in label  # the pin failed; it did not answer


def test_label_falls_back_only_when_nothing_answered():
    mod = types.SimpleNamespace(_LAST_CLOUD_SLUG="", _LAST_MODEL="")
    assert stt_server._answered_model(mod, "groq") == "groq"
    # Nothing answered: the label is whatever local model the hardware picker
    # chooses, never the old hard-coded "master-ai" placeholder.
    assert stt_server._answered_model(mod) == stt_server._local_model_label()
    mod._LAST_MODEL = "local/qwen2.5:7b"
    assert stt_server._answered_model(mod, "groq") == "local/qwen2.5:7b"
