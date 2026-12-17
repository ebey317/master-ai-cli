"""Integration: the status bar and /agents read the real delegation board."""

import importlib.util
import pathlib
import sys
import types

import delegate_runner as dr
import master_ai
import subagent_registry as sr
import subagent_status as ss


def _clean_board():
    ss.reset()


def _load_worktree_master_ai():
    path = pathlib.Path(__file__).resolve().parents[1] / "master_ai.py"
    spec = importlib.util.spec_from_file_location("_worktree_master_ai", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_worktree_sensei_tui():
    path = pathlib.Path(__file__).resolve().parents[1] / "sensei_tui.py"
    spec = importlib.util.spec_from_file_location("_worktree_sensei_tui", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SenseiApp


def test_draw_status_bar_shows_running_subagent(capsys, monkeypatch):
    _clean_board()
    wa = _load_worktree_master_ai()
    key = ss.start("review auth path", activity="reading tests", progress=0.25)
    ss.update(key, state="working")
    monkeypatch.setattr(wa, "_term_cols", lambda: 140)
    monkeypatch.setattr(wa, "_SENSEI_APP", None)

    wa.draw_status_bar([])
    out = capsys.readouterr().out
    assert "SUBAGENTS" in out
    assert "review auth path" in out
    assert "reading tests" in out
    assert "25%" in out
    ss.finish(key, ok=True)


def test_agents_live_expands_running_and_registered_sections(capsys, monkeypatch):
    _clean_board()
    wa = _load_worktree_master_ai()
    key = ss.start("review auth path", activity="reading tests", progress=0.25)
    monkeypatch.setattr(wa, "_term_cols", lambda: 140)

    wa._handle_agents("agents live")
    out = capsys.readouterr().out
    assert "SUBAGENTS" in out
    assert "review auth path" in out
    assert "reading tests" in out
    assert "Registered subagents" in out

    wa._handle_agents("agents")
    out2 = capsys.readouterr().out
    assert "SUBAGENTS" in out2
    assert "review auth path" in out2
    assert "Registered subagents" in out2
    ss.finish(key, ok=True)


def test_run_subagent_tracks_live_then_finishes(monkeypatch):
    _clean_board()
    monkeypatch.setattr(master_ai, "PINNED_MODEL", None)
    monkeypatch.setattr(master_ai, "DEFAULT_LOCAL_MODEL", "local:test")

    observed = {}

    def fake_ask(history, model=None, timeout=None):
        observed["running"] = len(ss.running())
        return "DONE: all good"

    monkeypatch.setattr(master_ai, "ask_local_stream", fake_ask)
    monkeypatch.setattr(
        master_ai,
        "process_reply",
        lambda reply, history, streamed=False, continue_after_tools=False: "done",
    )

    result = dr.run_subagent("local: review auth path", max_turns=2)
    assert result["ok"] is True
    assert observed.get("running") == 1
    items = ss.snapshot(include_finished=True)
    assert any("review auth path" in i.name for i in items)
    assert ss.running() == []


def test_registry_run_tracks_subagent(monkeypatch):
    _clean_board()
    sr._REGISTRY["fake_agent"] = sr.Subagent(
        "fake_agent",
        "fake for status tests",
        lambda task, context=None: {"summary": "ok"},
    )
    out = sr.run("fake_agent", "do the thing")
    assert out.get("summary") == "ok"
    items = ss.snapshot(include_finished=True)
    assert any(i.name == "fake_agent" and i.state == "done" for i in items)


def test_tui_renderer_includes_live_agents():
    _clean_board()
    SenseiApp = _load_worktree_sensei_tui()
    key = ss.start("review auth path", activity="reading tests", progress=0.25)
    app = types.SimpleNamespace(_subagents=ss.snapshot())
    fragments = SenseiApp._render_subagents(app)
    text = "".join(text for _style, text in fragments)
    assert "SUBAGENTS" in text
    assert "review auth path" in text
    assert "reading tests" in text
    assert "25%" in text
    ss.finish(key, ok=True)
