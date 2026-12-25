"""Sub-agents run in the background (Lijah, 2026-12-25: "make sub-agents run in
the background").

What he was promised, each checked below through the real code paths:
- the chat stays free: the reply that asks for a sub-agent returns while the
  sub-agent is still working;
- its output stays off his thread and goes to a log `agents log` shows;
- it never takes his typing or a pending answer as its own;
- its result comes back later as a new turn for the model;
- a code reload waits for it instead of ending it mid-job.
Without the Sensei screen (plain terminal, web app, agent windows) a
sub-agent still runs inside the reply, as before.
"""

from __future__ import annotations

import builtins
import io
import os
import queue
import sys
import threading

import pytest

import background_subagents
import delegate_runner
import dispatch
import master_ai

WAIT = 10  # seconds; a generous bound so a slow machine never flakes


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def screen(tmp_path, monkeypatch, capsys):
    """A Sensei window with its screen open, and nothing real touched. What
    reaches the window's thread is what capsys sees on stdout."""
    background_subagents.reset()
    inbox: queue.Queue = queue.Queue()
    seen: list[str] = []
    monkeypatch.setattr(master_ai, "CHATS_DIR", tmp_path)
    monkeypatch.setattr(master_ai, "log", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setitem(master_ai.__dict__, "_TUI_INPUT_QUEUE", inbox)
    monkeypatch.setattr(master_ai, "_SENSEI_APP", object())
    gates: list[threading.Event] = []

    class Screen:
        def __init__(self) -> None:
            self.inbox, self.dir = inbox, tmp_path

        def thread_text(self) -> str:
            seen.append(capsys.readouterr().out)
            return "".join(seen)

        def gate(self) -> threading.Event:
            ev = threading.Event()
            gates.append(ev)
            return ev

        def wait_done(self) -> None:
            assert inbox.get(timeout=WAIT) == background_subagents.DONE

    yield Screen()
    for ev in gates:  # never leave a sub-agent thread blocked
        ev.set()
    background_subagents.reset()


class _Calls(list):
    """Threads the fake sub-agent ran on; `began` is set once it starts."""

    def __init__(self) -> None:
        super().__init__()
        self.began = threading.Event()


def _fake_delegate(monkeypatch, gate, *, prints=(), summary="found it"):
    calls = _Calls()

    def delegate_task(goal, context=None, max_turns=10, timeout_s=300, **_):
        calls.append(threading.current_thread())
        calls.began.set()
        for line in prints:
            print(line)
        gate.wait(WAIT)
        return {
            "ok": True,
            "summary": summary,
            "workdir": (context or {}).get("cwd", ""),
            "stdout": "[turn 1] READ: config.toml",
        }

    monkeypatch.setattr(delegate_runner, "delegate_task", delegate_task)
    return calls


def test_the_reply_returns_while_the_sub_agent_is_still_working(screen, monkeypatch):
    gate = screen.gate()
    calls = _fake_delegate(monkeypatch, gate, summary="the config is config.toml")
    history: list = []

    dispatch.process_reply("SUBAGENT: find the config file", history)

    # The old code ran the goal right here and only returned when it was done.
    assert [i["goal"] for i in background_subagents.running()] == [
        "find the config file"
    ]
    assert calls.began.wait(WAIT)
    assert calls[0] is not threading.current_thread()
    assert "[SUBAGENT STARTED] goal='find the config file'" in history[-1]["content"]

    gate.set()
    screen.wait_done()
    (item,) = background_subagents.take_results()
    assert item["result"]["summary"] == "the config is config.toml"


def test_what_it_prints_goes_to_its_log_not_the_thread(screen, monkeypatch):
    gate = screen.gate()

    def work(goal):
        print("sub-agent: reading config.toml")
        # Model calls run on the cloud-call pool; they stay in the log too.
        master_ai._CLOUD_CALL_EXECUTOR.submit(print, "sub-agent: model call").result()
        gate.wait(WAIT)
        return {"ok": True, "summary": "done"}

    info = background_subagents.start(
        "read the config",
        run=work,
        wake=lambda: screen.inbox.put(background_subagents.DONE),
        log_dir=screen.dir / "logs",
    )
    print("main chat: still talking")
    gate.set()
    screen.wait_done()

    thread_text = screen.thread_text()
    assert "main chat: still talking" in thread_text
    assert "sub-agent" not in thread_text
    log_text = info["log"].read_text()
    assert "sub-agent: reading config.toml" in log_text
    assert "sub-agent: model call" in log_text

    master_ai._handle_agents("agents log 1")
    shown = screen.thread_text()
    assert "read the config" in shown
    assert "sub-agent: reading config.toml" in shown


def test_it_never_takes_the_operators_typing_or_pending_answer(screen, monkeypatch):
    # Lijah is at a live terminal with an answer already waiting in the
    # confirm queue; anything that reads input would take his typing.
    monkeypatch.setattr(sys, "stdin", _Tty())
    typed = []
    monkeypatch.setattr(builtins, "input", lambda *a: typed.append(a) or "1")
    while not master_ai._CONFIRM_IQ.empty():
        master_ai._CONFIRM_IQ.get_nowait()
    master_ai._CONFIRM_IQ.put("his answer")
    armed = []

    @master_ai._awaiting_confirm
    def a_confirm():
        armed.append(master_ai._AWAITING_CONFIRM.is_set())
        return master_ai._safe_choice(
            "Run it? ", options=[("1", "", "Yes"), ("3", "", "No")]
        )

    answers = {}

    def work(goal):
        answers["choice"] = a_confirm()
        answers["input"] = master_ai._safe_input("Name? ", audit_cmd="x")
        answers["text"] = master_ai._safe_text("Edit: ")
        answers["send"] = master_ai._operator_answer("> ")
        return {"ok": True, "summary": "asked nothing"}

    background_subagents.start(
        "ask things",
        run=work,
        wake=lambda: screen.inbox.put(background_subagents.DONE),
        log_dir=screen.dir,
    )
    screen.wait_done()

    assert answers == {"choice": None, "input": None, "text": None, "send": ""}
    assert typed == []
    assert armed == [False]
    assert master_ai._CONFIRM_IQ.get_nowait() == "his answer"


def test_the_result_comes_back_as_a_new_turn(screen, monkeypatch):
    gate = screen.gate()
    _fake_delegate(monkeypatch, gate, summary="the config is config.toml")
    turns = []
    monkeypatch.setattr(
        master_ai, "handle", lambda text, history, **k: turns.append(text) or "ok"
    )
    monkeypatch.setattr(master_ai, "_request_auto_save", lambda h: None)
    monkeypatch.setattr(master_ai, "TTS_ENABLED", False)
    history: list = []

    dispatch.process_reply("SUBAGENT: find the config file", history)
    gate.set()
    screen.wait_done()
    master_ai._deliver_subagent_results(history)

    (text,) = turns
    assert text.startswith("[SUBAGENT RESULT] goal='find the config file' ok=True")
    assert "the config is config.toml" in text
    assert "ran in the background" in text
    assert "finished in" in screen.thread_text()
    assert not background_subagents.has_results()


def test_a_second_ask_for_a_running_goal_does_not_start_another(screen, monkeypatch):
    gate = screen.gate()
    _fake_delegate(monkeypatch, gate)
    history: list = []

    dispatch.process_reply("SUBAGENT: find the config file", history)
    dispatch.process_reply("SUBAGENT: find the  config file", history)

    assert len(background_subagents.running()) == 1
    assert "[SUBAGENT NOT STARTED]" in history[-1]["content"]
    assert "already running" in history[-1]["content"]


def test_a_code_reload_waits_for_running_sub_agents(screen, monkeypatch):
    gate = screen.gate()
    restarts = []
    monkeypatch.setattr(master_ai, "_STARTUP_CODE_MTIME", -1.0)
    monkeypatch.setattr(master_ai.os, "execvp", lambda *a: restarts.append(a))
    monkeypatch.setattr(master_ai, "save_session", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_write_resume_flag", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "play_anim", lambda *a, **k: None)
    monkeypatch.setattr(master_ai.time, "sleep", lambda s: None)
    background_subagents.start(
        "slow job",
        run=lambda g: gate.wait(WAIT) and {"ok": True},
        wake=lambda: screen.inbox.put(background_subagents.DONE),
        log_dir=screen.dir,
    )

    master_ai._reload_if_code_changed([], "")
    assert restarts == []
    assert master_ai._background_agents_hold_reload()

    gate.set()
    screen.wait_done()
    assert not master_ai._background_agents_hold_reload()


def test_a_restart_he_asks_for_tells_the_model_which_agents_it_ended(
    screen, monkeypatch
):
    gate = screen.gate()
    background_subagents.start(
        "slow job",
        run=lambda g: gate.wait(WAIT) and {"ok": True},
        wake=lambda: None,
        log_dir=screen.dir,
    )
    history: list = []

    master_ai._say_background_agents_stopping(history)

    assert "stopped by the restart: slow job" in screen.thread_text()
    assert history[-1]["content"].startswith("[SUBAGENT STOPPED] goal='slow job'")


def test_without_the_screen_a_sub_agent_still_runs_inside_the_reply(
    screen, monkeypatch
):
    monkeypatch.setitem(master_ai.__dict__, "_TUI_INPUT_QUEUE", None)
    gate = screen.gate()
    gate.set()
    calls = _fake_delegate(monkeypatch, gate, summary="the config is config.toml")
    history: list = []

    dispatch.process_reply("SUBAGENT: find the config file", history)

    assert calls == [threading.current_thread()]
    assert background_subagents.running() == []
    assert history[-1]["content"].startswith("[SUBAGENT RESULT]")
    assert "the config is config.toml" in history[-1]["content"]


def test_a_sub_agent_does_not_undo_a_folder_change_the_chat_made(tmp_path, monkeypatch):
    start, moved_to = tmp_path / "start", tmp_path / "elsewhere"
    start.mkdir()
    moved_to.mkdir()
    monkeypatch.chdir(start)
    asked, answer = threading.Event(), threading.Event()

    def ask_cloud(history, provider=None):
        asked.set()
        answer.wait(WAIT)
        return "the answer"

    monkeypatch.setattr(master_ai, "ask_cloud", ask_cloud)
    monkeypatch.setattr(master_ai, "process_reply", lambda *a, **k: "the answer")
    monkeypatch.setattr(delegate_runner, "free_worker_provider", lambda: "worker")
    worker = threading.Thread(
        target=delegate_runner._run_subagent_impl,
        args=("look around",),
        kwargs={"context": {"cwd": str(start)}},
    )
    worker.start()
    try:
        assert asked.wait(WAIT)
        os.chdir(moved_to)  # the main chat moves on while it works
    finally:
        answer.set()
        worker.join(WAIT)

    assert os.getcwd() == str(moved_to)


def test_saying_it_will_report_back_right_after_starting_is_not_a_stall(screen):
    # "I'll check back" with nothing run is normally a stall and gets re-asked;
    # right after sub-agents start, it is simply true.
    reply = "On it. I'll check back here when the sub-agent has its answer."
    started = [{"role": "user", "content": "[SUBAGENT STARTED] goal='find it'"}]
    plain = [{"role": "user", "content": "where is the config file?"}]

    assert dispatch.process_reply(reply, started) == reply
    assert len(started) == 1

    assert dispatch.process_reply(reply, plain) is None
    assert plain[-1]["content"].startswith("[Directive repair]")
