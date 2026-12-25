"""Two windows that start in the same second keep separate chats.

2026-12-24: a chat file is named after the second its window started. Both
default-profile Senseis restarted at 9:13:03 PM, both saved to
1798164783.chat, and they took turns overwriting each other until 11:03 PM.
Lijah's 10:57 restart reopened that file: his own thread only because his
window happened to save last.
"""

import os
from unittest import mock

import pytest

import master_ai
import session_store

SAME_SECOND = 1798164783
LIJAH = [
    {"role": "user", "content": "ok so read that file to me then"},
    {"role": "assistant", "content": "Here it is, read straight through."},
]
LEARNING = [
    {"role": "user", "content": "how does your thinking skill help with that?"},
    {"role": "assistant", "content": "It runs a short plan before acting."},
]


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(master_ai, "CHATS_DIR", tmp_path)
    monkeypatch.setattr(master_ai, "SESSION_TS", SAME_SECOND)
    monkeypatch.setattr(master_ai, "_SESSION_TS_CLAIMED", None, raising=False)
    monkeypatch.setattr(master_ai, "summarize_session", lambda h: ("", ""))
    monkeypatch.setattr(master_ai, "log", lambda *a, **k: None)
    return tmp_path


def _window_saves(pid, history):
    """One window's first save: its own process id, its own start second."""
    master_ai.SESSION_TS = SAME_SECOND
    master_ai._SESSION_TS_CLAIMED = None
    with mock.patch.object(os, "getpid", return_value=pid):
        master_ai.save_session(list(history), silent=True)
    return master_ai.SESSION_TS


def _said(path):
    return [line.split(": ", 1)[1] for line in path.read_text().splitlines()]


def test_two_windows_that_start_in_the_same_second_keep_separate_chats(profile):
    lijah_ts = _window_saves(3875517, LIJAH)
    learning_ts = _window_saves(3657976, LEARNING)

    assert lijah_ts == SAME_SECOND
    assert learning_ts == SAME_SECOND + 1
    assert _said(profile / f"{lijah_ts}.chat") == [m["content"] for m in LIJAH]
    assert _said(profile / f"{learning_ts}.chat") == [m["content"] for m in LEARNING]


def test_a_window_keeps_its_name_on_every_later_save(profile):
    first = _window_saves(3875517, LIJAH)
    master_ai.save_session(LIJAH + LEARNING, silent=True)
    assert first == master_ai.SESSION_TS
    assert len(_said(profile / f"{first}.chat")) == 4


def test_a_chat_an_older_build_wrote_is_not_taken_over(profile):
    (profile / f"{SAME_SECOND}.chat").write_text("[2026-12-24 09:13 PM] You: theirs\n")
    taken_over = session_store.claim_session_ts(profile, SAME_SECOND, 1)
    assert taken_over == SAME_SECOND + 1


def test_a_window_that_never_saved_does_not_reopen_the_other_ones_chat(profile):
    # Lijah's window saved under the shared second; the other one said nothing.
    _window_saves(3875517, LIJAH)
    master_ai.SESSION_TS = SAME_SECOND
    master_ai._SESSION_TS_CLAIMED = None
    with mock.patch.object(master_ai, "_RESUMED_FROM", ""):
        assert master_ai._resume_source() == ""


def test_when_claims_cannot_be_written_the_old_name_is_kept(tmp_path):
    blocked = tmp_path / "file-not-dir"
    blocked.write_text("x")
    assert session_store.claim_session_ts(blocked, SAME_SECOND, 1) == SAME_SECOND
