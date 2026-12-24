"""Suggested next prompt: after a turn, Sensei guesses what Lijah will type
next, shows it as faint text in the empty input box, and Tab fills it in.

Oracle: Hermes Agent's behaviour, which Lijah uses every day ("everybody hits
tab"): one line of 2 to 12 words in the user's voice; NONE means no guess;
the assistant's own voice ("let me check...") is never offered; a guess that
arrives after the user has moved on never shows; typing replaces it. Wrong
behaviours rejected: an empty box Tab doing nothing while a guess shows, a
late guess landing on top of the next turn, a guess overwriting typed text,
a directive (RUN:) or the assistant's voice offered as the user's next words,
a guess asked for when the turn did not end on a reply.
"""

from __future__ import annotations

import types

import prompt_suggestion as ps
from sensei_tui import SenseiApp

CHAT = [
    {"role": "user", "content": "check the agents"},
    {"role": "assistant", "content": "Hermes is idle, OpenCode is working."},
    {"role": "user", "content": "merge the palette branch"},
    {"role": "assistant", "content": "Merged and tested. Want me to push it?"},
]


def test_clean_keeps_one_line_in_the_users_voice():
    assert ps.clean("push the fork web app branch") == "push the fork web app branch"
    assert ps.clean('Suggestion: "yes, push it"\nmore') == "yes, push it"
    assert ps.clean("NONE") is None
    assert ps.clean("Let me push that for you") is None  # assistant voice
    assert ps.clean("RUN: git push") is None  # never a directive
    assert ps.clean("ok") is None  # under 2 words
    assert ps.clean(" ".join(["word"] * 15)) is None  # over 14 words
    assert ps.clean(None) is None


def test_only_after_a_real_reply_with_some_history():
    assert ps.worth_predicting(CHAT)
    assert not ps.worth_predicting(CHAT[:2])  # first reply only
    assert not ps.worth_predicting(CHAT[:3])  # ends on the user
    assert not ps.worth_predicting(CHAT[:3] + [{"role": "assistant", "content": ""}])


def test_predict_asks_once_with_the_chat_and_cleans_the_answer():
    seen = []

    def ask(messages):
        seen.append(messages)
        return "yes, push the fork branch"

    assert ps.predict(CHAT, ask) == "yes, push the fork branch"
    assert len(seen) == 1
    body = seen[0][0]["content"]
    assert "Predict the next message" in body and "merge the palette branch" in body
    assert (
        ps.predict(CHAT, lambda m: (_ for _ in ()).throw(RuntimeError("down"))) is None
    )


def test_backoff_after_twenty_unused_guesses_then_resets_when_one_is_taken():
    b = ps.Backoff()
    for _ in range(ps.BACKOFF_AFTER):
        b.offered = "push it"
        b.score("something else")
    assert [b.due() for _ in range(ps.BACKOFF_EVERY)].count(True) == 1
    b.offered = "push it"
    b.score("push it now please")  # taken and extended
    assert b.misses == 0 and b.due()


def _tab(app):
    for binding in app._app.key_bindings.bindings:
        if getattr(binding.handler, "__name__", "") == "_tab_accept":
            buf = app._input.buffer
            binding.handler(types.SimpleNamespace(current_buffer=buf, app=app._app))
            return
    raise AssertionError("no Tab handler")


def test_tui_shows_the_guess_and_tab_on_empty_box_fills_it():
    app = SenseiApp()
    token = app.suggestion_token()
    assert app.set_suggestion("push the fork web app branch", token)
    assert app._input.buffer.suggestion.text == "push the fork web app branch"
    _tab(app)
    assert app._input.text == "push the fork web app branch"


def test_tui_late_guess_never_lands_after_a_submit():
    app = SenseiApp()
    token = app.suggestion_token()
    app._on_submit = lambda t: None
    app._safe_dispatch("next question")  # the user moved on
    assert not app.set_suggestion("stale guess here", token)
    assert app._input.buffer.suggestion is None


def test_tui_never_puts_a_guess_over_typed_text():
    app = SenseiApp()
    app._input.text = "my own words"
    assert not app.set_suggestion("a different guess", app.suggestion_token())
    assert app._input.text == "my own words"


def test_asks_the_sessions_own_model_first_then_free_lanes(monkeypatch):
    # Seen live 2026-12-20: the shared free lanes were rate-limited (the
    # session label hits them at the same moment), so no guess ever showed.
    # Hermes asks the session's own model; so does Sensei now.
    import master_ai

    calls = []
    monkeypatch.setattr(
        master_ai, "PINNED_MODEL", "opencode-go::some-model", raising=False
    )
    monkeypatch.setattr(
        master_ai,
        "_ask_opencode_go",
        lambda m, a, b: calls.append(("own", a)) or "yes do it",
    )
    monkeypatch.setattr(
        master_ai,
        "_ask_cloud_for_label",
        lambda m: calls.append(("free", None)) or "free guess",
    )
    assert (
        master_ai._ask_for_suggestion([{"role": "user", "content": "x"}]) == "yes do it"
    )
    assert calls == [("own", "some-model")]

    calls.clear()
    monkeypatch.setattr(
        master_ai, "_ask_opencode_go", lambda m, a, b: calls.append(("own", a)) or ""
    )
    assert (
        master_ai._ask_for_suggestion([{"role": "user", "content": "x"}])
        == "free guess"
    )
    assert calls == [("own", "some-model"), ("free", None)]


def test_private_turn_uses_only_the_pinned_model(monkeypatch):
    # Lijah's rule: picking a cloud model is the approval to send to it, and
    # the private turn already went there. The guess may go to that same
    # model, never to the shared free lanes; with nothing pinned, no request.
    import threading

    import master_ai

    sent, done = [], threading.Event()

    class App:
        def suggestion_token(self):
            return 1

        def set_suggestion(self, text, token):
            sent.append(("shown", text))
            done.set()
            return True

    monkeypatch.setattr(master_ai, "_SENSEI_APP", App(), raising=False)
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE", True, raising=False)
    monkeypatch.setattr(master_ai, "_SUGGEST_BACKOFF", ps.Backoff(), raising=False)
    monkeypatch.setattr(
        master_ai,
        "_ask_cloud_for_label",
        lambda m: sent.append(("free", 1)) or "free one",
    )
    monkeypatch.setattr(
        master_ai, "PINNED_MODEL", "opencode-go::some-model", raising=False
    )
    monkeypatch.setattr(
        master_ai, "_ask_opencode_go", lambda m, a, b: "yes add those modes"
    )
    master_ai.maybe_suggest_next_prompt(CHAT)
    assert done.wait(5)
    assert sent == [("shown", "yes add those modes")]

    sent.clear()
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "", raising=False)
    monkeypatch.setattr(
        master_ai,
        "_SENSEI_APP",
        type(
            "A",
            (),
            {
                "suggestion_token": lambda self: (_ for _ in ()).throw(
                    AssertionError("no guess")
                )
            },
        )(),
        raising=False,
    )
    master_ai.maybe_suggest_next_prompt(CHAT)
    assert sent == []


def test_a_web_caller_gets_the_guess_when_no_screen_is_open(monkeypatch):
    # 2026-12-24, Lijah: "bring the prompt suggestion to the web app chat".
    # With no terminal screen open the harness used to return before asking;
    # a sink lets the web bridge keep the guess instead.
    import threading

    import master_ai

    got, done = [], threading.Event()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None, raising=False)
    monkeypatch.setattr(master_ai, "_SUGGEST_BACKOFF", ps.Backoff(), raising=False)
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE", False, raising=False)
    monkeypatch.setattr(
        master_ai, "PINNED_MODEL", "opencode-go::some-model", raising=False
    )
    monkeypatch.setattr(
        master_ai, "_ask_opencode_go", lambda m, a, b: "yes add those modes"
    )

    def sink(text):
        got.append(text)
        done.set()
        return True

    master_ai.maybe_suggest_next_prompt(CHAT, sink=sink)
    assert done.wait(5)
    assert got == ["yes add those modes"]
    assert master_ai._SUGGEST_BACKOFF.offered == "yes add those modes"


def test_a_sink_that_says_no_leaves_the_guess_unoffered(monkeypatch):
    import threading

    import master_ai

    done = threading.Event()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None, raising=False)
    monkeypatch.setattr(master_ai, "_SUGGEST_BACKOFF", ps.Backoff(), raising=False)
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE", False, raising=False)
    monkeypatch.setattr(
        master_ai, "PINNED_MODEL", "opencode-go::some-model", raising=False
    )
    monkeypatch.setattr(
        master_ai, "_ask_opencode_go", lambda m, a, b: "yes add those modes"
    )

    def sink(text):
        done.set()
        return False

    master_ai.maybe_suggest_next_prompt(CHAT, sink=sink)
    assert done.wait(5)
    assert master_ai._SUGGEST_BACKOFF.offered is None


def test_no_screen_and_no_sink_still_asks_nothing(monkeypatch):
    import time

    import master_ai

    called = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None, raising=False)
    monkeypatch.setattr(
        master_ai, "_ask_opencode_go", lambda m, a, b: called.append(1) or "x"
    )
    master_ai.maybe_suggest_next_prompt(CHAT)  # no sink, no screen
    time.sleep(0.2)
    assert called == []
