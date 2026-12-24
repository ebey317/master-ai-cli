"""The bridge keeps the web app's next-message guess.

2026-12-24, Lijah: "bring the prompt suggestion to the web app chat". Sensei
guesses his next message after a real web turn; the bridge stores it per
session and the page reads it through GET /suggestion.
"""

from __future__ import annotations

import time

import stt_server


def _key(session_id):
    return stt_server._api_session_key("pupil", session_id)


def test_a_guess_is_kept_for_its_session_and_ages_out():
    key = _key("sess-keep")
    assert stt_server._web_suggestion_keep(key, "Can you compare them?", "t1") is True
    got = stt_server._web_suggestion_for(key)
    assert got["text"] == "Can you compare them?"
    assert got["turn_id"] == "t1"
    # A guess is worth a couple of minutes, not a day.
    with stt_server._WEB_SUGGESTIONS_LOCK:
        stt_server._WEB_SUGGESTIONS[key]["created"] = time.time() - 4000
    assert stt_server._web_suggestion_for(key) == {}


def test_an_empty_guess_is_not_kept():
    assert stt_server._web_suggestion_keep(_key("sess-empty"), "   ") is False
    assert stt_server._web_suggestion_for(_key("sess-empty")) == {}


def test_one_session_never_sees_another_sessions_guess():
    assert stt_server._web_suggestion_keep(_key("sess-a"), "push the branch") is True
    assert stt_server._web_suggestion_for(_key("sess-b")) == {}


def test_the_spawned_guess_appends_the_reply_and_keeps_the_answer():
    seen = {}

    class Module:
        def maybe_suggest_next_prompt(self, history, sink=None):
            seen["history"] = history
            seen["sink"] = sink

    stt_server._spawn_web_suggestion(
        Module(),
        _key("sess-spawn"),
        [{"role": "user", "content": "hi"}],
        "the reply",
        "t9",
    )
    assert seen["history"][-1] == {"role": "assistant", "content": "the reply"}
    assert seen["sink"]("the guess") is True
    assert stt_server._web_suggestion_for(_key("sess-spawn"))["text"] == "the guess"
