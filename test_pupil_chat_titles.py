"""Pupil chats get titled, and reopened, with what Elijah actually typed."""

import stt_server

WRAPPED = (
    "[API REQUEST] source: pupil Branch B: you have BOTH lanes ... "
    "[USER PROMPT] What's the weather tomorrow in Indianapolis?  "
    "[Current task list — 5/5 done, read fresh from disk] All tasks done."
)


def test_operator_words_unwraps_the_api_turn():
    assert (
        stt_server._operator_words(WRAPPED)
        == "What's the weather tomorrow in Indianapolis?"
    )


def test_wrapper_without_a_prompt_is_not_shown():
    assert (
        stt_server._operator_words("[API REQUEST] source: pupil Branch B: lanes...")
        == ""
    )


def test_plain_sensei_text_passes_through():
    assert stt_server._operator_words("kick my session") == "kick my session"


def test_title_is_first_real_question(tmp_path):
    chat = tmp_path / "pupil_abc.chat"
    chat.write_text(
        "[2026-12-13 09:00 PM] You: Continue automatically from the summary\n"
        f"[2026-12-13 09:01 PM] You: {WRAPPED}\n"
        "[2026-12-13 09:01 PM] AI: Cold and damp.\n"
    )
    assert (
        stt_server._chat_title(str(chat))
        == "What's the weather tomorrow in Indianapolis?"
    )


def test_long_title_is_trimmed(tmp_path):
    chat = tmp_path / "c.chat"
    chat.write_text("[t] You: " + "word " * 40 + "\n")
    title = stt_server._chat_title(str(chat))
    assert len(title) <= 60 and title.endswith("…")
