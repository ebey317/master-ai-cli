#!/usr/bin/env python3
"""A code reload brings the whole conversation back, not a summary of it.

2026-12-24: every restart reopened Lijah's thread as a few-line summary, so
each code change by any agent cut it down (8:47, 9:02, 9:09 and 9:13 PM that
night). His kerosene / B100 messages were not in the chat after 9:02. Lijah:
"bring back the whole conversation". Save + refresh is the deliberate
compaction and still comes back as its summary.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.expanduser("~/scripts"))

import master_ai  # noqa: E402
import runtime_state  # noqa: E402

# Shaped like his 12-24 evening thread: talk, a subagent result, more talk.
CONVERSATION = [
    {
        "role": "user",
        "content": "tell me if it would be easy to run a kerosene heater on B100",
    },
    {"role": "assistant", "content": "Short answer: no.\nB100 gels in the cold."},
    {
        "role": "user",
        "content": "[SUBAGENT RESULT] goal='Research cold-flow improvers'\nCloud point drops 3-5 C.",
    },
    {"role": "assistant", "content": "Got the research back."},
    {"role": "user", "content": "so how do i winterize it at home"},
    {"role": "assistant", "content": "Store it above freezing and blend 20% kerosene."},
]


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setattr(master_ai, "CHATS_DIR", tmp_path)
    monkeypatch.setattr(master_ai, "RESUME_FLAG", tmp_path / "resume")
    monkeypatch.setattr(master_ai, "_RELOAD_CARRY_FILE", tmp_path / "carry")
    monkeypatch.setattr(master_ai, "SESSION_TS", "1798164164")
    monkeypatch.setattr(master_ai, "_RESUMED_FROM", "")
    monkeypatch.setattr(master_ai, "_STARTUP_CODE_MTIME", 1.0)
    monkeypatch.setattr(
        master_ai, "summarize_session", lambda h: ("Biodiesel", "• the summary")
    )
    # The test home links ~/scripts to the real one: keep test lines out of
    # Sensei's real master.log (they read like a live restart).
    monkeypatch.setattr(master_ai, "log", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_clear_tmux_scrollback", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "play_anim", lambda *a, **k: None)
    monkeypatch.setattr(master_ai.time, "sleep", lambda s: None)
    monkeypatch.setattr(master_ai.subprocess, "run", lambda *a, **k: None)
    restarts = []
    monkeypatch.setattr(master_ai.os, "execvp", lambda *a: restarts.append(a))
    return restarts


def test_a_code_reload_brings_back_every_message_not_a_summary(window):
    master_ai._reload_if_code_changed(list(CONVERSATION), None)
    assert window, "the reload never restarted"

    chat, whole = master_ai._take_resume_flag()
    assert whole
    history: list = []
    master_ai._restore_whole_conversation(Path(chat), history)

    assert history == CONVERSATION
    assert not any("the summary" in m["content"] for m in history)


def test_save_and_refresh_still_comes_back_as_its_summary(window):
    master_ai.handle_save_refresh(list(CONVERSATION))
    assert window, "save + refresh never restarted"

    chat, whole = master_ai._take_resume_flag()
    assert chat.endswith("1798164164.chat")
    assert whole is False


def test_a_note_from_an_older_build_counts_as_a_reload(window):
    # Builds before 2026-12-24 wrote just the chat path.
    master_ai.RESUME_FLAG.write_text("/x/1798164164.chat")
    assert master_ai._take_resume_flag() == ("/x/1798164164.chat", True)


def test_a_missing_or_empty_chat_brings_nothing_back(window, tmp_path):
    history: list = []
    assert master_ai._restore_whole_conversation(tmp_path / "gone.chat", history) == ""
    (tmp_path / "empty.chat").write_text("")
    assert master_ai._restore_whole_conversation(tmp_path / "empty.chat", history) == ""
    assert history == []


def test_a_subagent_result_already_in_the_conversation_is_not_added_twice():
    result = "[SUBAGENT RESULT] goal='Research cold-flow improvers'\nCloud point drops 3-5 C."
    back = [dict(m) for m in CONVERSATION]
    assert runtime_state.restore_subagents([("sa-1", result)], back) == 0
    assert back == CONVERSATION

    fresh: list = []
    assert runtime_state.restore_subagents([("sa-1", result)], fresh) == 1
    assert result in fresh[0]["content"]


def test_an_agent_window_that_already_has_its_conversation_gets_no_second_copy(
    window, tmp_path
):
    # agent_pane.restore() puts an agent window's conversation back from its
    # history.json before the restart code runs (12-24: Tahuti's window went
    # 40 -> 80 -> 120 messages, the same 40 again on every restart).
    chat = tmp_path / "1798164785.chat"
    master_ai.SESSION_TS = "1798164785"
    master_ai.save_session(list(CONVERSATION), silent=True)
    history = [dict(m) for m in CONVERSATION]  # what agent_pane.restore() gave

    assert master_ai._restore_whole_conversation(chat, history)
    assert history == CONVERSATION
