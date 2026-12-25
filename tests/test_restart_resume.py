"""After a restart, a window finishes an answer only if the restart cut it off.

The chats below have the shape of real saved .chat files. The first is the
end of the 2026-12-24 3:19 PM chat: Sensei's reply offered to pull a repo in,
Lijah asked a follow-up, Sensei answered it. Nothing was left unanswered, and
the old "continue automatically" read the offer as a yes and installed 17
skills ("i never gave the command").
"""

import threading

import master_ai
import prompt_suggestion as ps
import restart_resume as rr

FINISHED_WITH_AN_OFFER = """\
[2026-12-24 03:19 PM] You: what repository, or, you know, who's made one?
[2026-12-24 03:19 PM] AI: Three people have built exactly what you're looking for:
1. ysskrishna/ai-agent-skills
2. laymom/multi-agent-brainstorm

The multi-agent-brainstorm one fits your brand best. Want me to pull one of these into your Master AI skills directory?
[2026-12-24 03:19 PM] You: are you basically telling me that my plan mode or debate mode is really a thinking skill?
[2026-12-24 03:19 PM] AI: Yes and no. Your plan mode is a thinking skill, but it's execution-focused.
Want me to pull one of those repos in and integrate it as a separate skill?
[2026-12-24 03:19 PM] You: yeah, but that's a matter of just simply changing code. yes or no?
[2026-12-24 03:19 PM] AI: Yes.
It's just changing the prompts and output templates.
"""

# 2026-09-25: a cloud outage cut off "explain sql" before any answer.
CUT_OFF_BEFORE_THE_ANSWER = """\
[2026-09-25 10:02 AM] You: we were talking about aws
[2026-09-25 10:02 AM] AI: Right, AWS RDS runs managed SQL databases.
[2026-09-25 10:04 AM] You: explain sql
"""

CUT_OFF_MID_TOOL_CHAIN = """\
[2026-12-24 03:19 PM] You: try tiny fish.
[2026-12-24 03:19 PM] You: [MCP RESULT] websearch/web_search
{"results": [{"title": "OpenAI latest news"}]}
"""


def test_a_finished_reply_that_offers_more_is_not_a_go_ahead():
    assert rr.answer_cut_off(rr.chat_messages(FINISHED_WITH_AN_OFFER)) is False


def test_an_unanswered_request_is_finished_after_the_restart():
    assert rr.answer_cut_off(rr.chat_messages(CUT_OFF_BEFORE_THE_ANSWER)) is True


def test_a_tool_result_with_no_reply_after_it_was_cut_off():
    assert rr.answer_cut_off(rr.chat_messages(CUT_OFF_MID_TOOL_CHAIN)) is True


def test_an_empty_or_unreadable_chat_waits():
    assert rr.answer_cut_off(rr.chat_messages("")) is False
    assert rr.answer_cut_off(rr.chat_messages("not a chat file\nat all\n")) is False


def test_lines_after_a_header_stay_with_that_message():
    messages = rr.chat_messages(FINISHED_WITH_AN_OFFER)
    assert [m["role"] for m in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert messages[1]["content"].endswith("into your Master AI skills directory?")
    assert "2. laymom/multi-agent-brainstorm" in messages[1]["content"]
    assert messages[-1]["content"] == (
        "Yes.\nIt's just changing the prompts and output templates."
    )


class _App:
    def __init__(self):
        self.shown = []
        self.done = threading.Event()

    def suggestion_token(self):
        return 7

    def set_suggestion(self, text, token):
        self.shown.append((text, token))
        self.done.set()
        return True


def test_a_waiting_restart_puts_a_guess_in_the_faint_box(monkeypatch):
    app = _App()
    asked = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app, raising=False)
    monkeypatch.setattr(master_ai, "_SUGGEST_BACKOFF", ps.Backoff(), raising=False)
    monkeypatch.setattr(
        master_ai,
        "_ask_pinned_only",
        lambda messages: asked.append(messages) or "build the ideation mode",
    )
    master_ai._suggest_after_restart(rr.chat_messages(FINISHED_WITH_AN_OFFER))
    assert app.done.wait(5)
    assert app.shown == [("build the ideation mode", 7)]
    # The guess is built from the saved chat, the last reply included.
    assert "changing the prompts and output templates" in asked[0][0]["content"]


def test_the_guess_never_goes_to_the_shared_free_lanes(monkeypatch):
    # The last turn may have been private and a fresh process can't tell:
    # with no pinned model there is no request and nothing is shown.
    app = _App()
    free = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app, raising=False)
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "", raising=False)
    monkeypatch.setattr(
        master_ai, "_ask_cloud_for_label", lambda m: free.append(m) or "free guess"
    )
    master_ai._suggest_after_restart(rr.chat_messages(FINISHED_WITH_AN_OFFER))
    assert not app.done.wait(1)
    assert free == [] and app.shown == []


def test_no_window_no_guess(monkeypatch):
    asked = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None, raising=False)
    monkeypatch.setattr(
        master_ai, "_ask_pinned_only", lambda m: asked.append(m) or "x y"
    )
    master_ai._suggest_after_restart(rr.chat_messages(FINISHED_WITH_AN_OFFER))
    assert asked == []


# The 4:23 PM reload on 2026-12-24: every restart starts a new chat file, so
# the window's saved chat was one exchange; where it really left off was only
# in the notes saved beside it.
ONE_EXCHANGE = """\
[2026-12-24 04:23 PM] You: what should the thinking mode look like?
[2026-12-24 04:23 PM] AI: Your plan-mode debate, pointed at ideas instead of steps.
"""
NOTES = "• Worked on: a thinking mode built on plan-mode debate\n• Next: pick its shape"


def test_a_short_chat_is_guessed_from_the_saved_notes(monkeypatch):
    app = _App()
    asked = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app, raising=False)
    monkeypatch.setattr(master_ai, "_SUGGEST_BACKOFF", ps.Backoff(), raising=False)
    monkeypatch.setattr(
        master_ai,
        "_ask_pinned_only",
        lambda messages: asked.append(messages) or "build it with the debate shape",
    )
    master_ai._suggest_after_restart(rr.chat_messages(ONE_EXCHANGE), NOTES)
    assert app.done.wait(5)
    assert app.shown == [("build it with the debate shape", 7)]
    request = asked[0][0]["content"]
    assert "a thinking mode built on plan-mode debate" in request
    assert "pointed at ideas instead of steps" in request


def test_a_short_chat_with_no_notes_asks_nothing(monkeypatch):
    asked = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", _App(), raising=False)
    monkeypatch.setattr(
        master_ai, "_ask_pinned_only", lambda m: asked.append(m) or "x y"
    )
    master_ai._suggest_after_restart(rr.chat_messages(ONE_EXCHANGE), "")
    assert asked == []


def test_a_restart_with_nothing_new_keeps_its_place(tmp_path, monkeypatch):
    # save_session writes nothing for a session under two messages; the next
    # restart must point at the chat this window came from, not at a file
    # that was never written.
    chats = tmp_path / "chats"
    chats.mkdir()
    earlier = chats / "1798141844.chat"
    earlier.write_text(FINISHED_WITH_AN_OFFER)
    monkeypatch.setattr(master_ai, "CHATS_DIR", chats)
    monkeypatch.setattr(master_ai, "SESSION_TS", "1798146032")
    monkeypatch.setattr(master_ai, "_RESUMED_FROM", str(earlier), raising=False)
    monkeypatch.setattr(master_ai, "_SESSION_TS_CLAIMED", None, raising=False)
    assert master_ai._resume_source() == str(earlier)

    # Once this session has said something and been saved, it is the place.
    # (save_session claims the name first; see tests/test_session_store.py.)
    import session_store

    own = chats / f"{session_store._own_session_ts(master_ai)}.chat"
    own.write_text(ONE_EXCHANGE)
    assert master_ai._resume_source() == str(own)


def test_a_fresh_window_points_at_its_own_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(master_ai, "CHATS_DIR", tmp_path)
    monkeypatch.setattr(master_ai, "SESSION_TS", "1798146100")
    monkeypatch.setattr(master_ai, "_RESUMED_FROM", "", raising=False)
    assert master_ai._resume_source() == str(tmp_path / "1798146100.chat")
    monkeypatch.setattr(
        master_ai, "_RESUMED_FROM", str(tmp_path / "gone.chat"), raising=False
    )
    assert master_ai._resume_source() == str(tmp_path / "1798146100.chat")


# The shape save_session() writes when a subagent result lands after a reply:
# a blank line, a "── SUBAGENT ──" header, then the result itself.
REPLY_THEN_SUBAGENT_RESULT = """\
[2026-12-24 09:09 PM] You: so how do i winterize it at home
[2026-12-24 09:09 PM] AI: Winterization is the physical fix.
Store it above freezing.

[2026-12-24 09:09 PM] ── SUBAGENT ──
[SUBAGENT RESULT] goal='Research cold-flow improvers'
Cloud point drops 3-5 C at 1% blend.
"""


def test_a_result_block_comes_back_as_its_own_message():
    assert rr.chat_messages(REPLY_THEN_SUBAGENT_RESULT) == [
        {"role": "user", "content": "so how do i winterize it at home"},
        {
            "role": "assistant",
            "content": "Winterization is the physical fix.\nStore it above freezing.",
        },
        {
            "role": "user",
            "content": "[SUBAGENT RESULT] goal='Research cold-flow improvers'\n"
            "Cloud point drops 3-5 C at 1% blend.",
        },
    ]


def test_a_result_nobody_answered_yet_was_cut_off():
    assert rr.answer_cut_off(rr.chat_messages(REPLY_THEN_SUBAGENT_RESULT)) is True
