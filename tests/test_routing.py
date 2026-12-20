"""Emoji never change what Sensei thinks was asked, and a question is never
turned into a file search (seen live 2026-12-20).

Oracle: Lijah's real dictated message from the Sensei pane,
"where is my suggestive 🤔 thinking layer located? is it a script, a
repository? what is it?", which the old shortcut ran as
`find / -name '*my suggestive 🤔 thinking layer ... what is it?*'`. A
question ABOUT something must reach a model. The file questions the golden
router tests already pin (test_router_golden.py) must still take the fast
path. Wrong behaviours rejected: running a find built from a whole
sentence, emoji inside a command, user words pasted unquoted into a shell
command, a lone emoji message turning into an empty prompt.
"""

from __future__ import annotations

import shlex

import pytest

import master_ai
import router
import routing

LIJAH_QUESTION = (
    "where is my suggestive 🤔 thinking layer located? "
    "is it a script, a repository? what is it?"
)


@pytest.fixture
def decide(monkeypatch):
    monkeypatch.setattr(master_ai, "load_keys", lambda: {})
    monkeypatch.setattr(master_ai, "_read_run_mode", lambda: "apocalypse")
    monkeypatch.setattr(master_ai, "MODE", "plan", raising=False)
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "", raising=False)
    monkeypatch.setenv("SENSEI_FAST_CLASSIFIER", "0")
    return lambda text: router.route([], text, image_path=None)


def test_question_about_a_thing_is_not_a_file_search(decide):
    assert routing._deterministic_intent_to_directive(LIJAH_QUESTION) is None
    d = decide(LIJAH_QUESTION)
    assert d["route"] != "deterministic_intent", d
    assert "find /" not in str(d.get("synth_reply", "")), d


@pytest.mark.parametrize(
    "text",
    [
        "where is biovega_field_manual.md on my computer",
        "where is the libreoffice templates folder on disk",
        "where is notes.md ✅",
        "🔍 find the libreoffice templates folder on disk",
    ],
)
def test_real_file_questions_still_take_the_fast_path(decide, text):
    d = decide(text)
    assert d["route"] == "deterministic_intent", d
    cmd = d["synth_reply"]
    assert cmd.startswith("RUNTERM: find / -iname "), cmd
    assert routing._STRAY_EMOJI_RE.search(cmd) is None, cmd
    # the glob is one quoted shell word, so the shell sees a single argument
    words = shlex.split(cmd[len("RUNTERM: ") :].split("2>/dev/null")[0])
    assert words[:3] == ["find", "/", "-iname"] and len(words) == 4, words


def test_named_file_glob_keeps_the_name():
    cmd = routing._deterministic_intent_to_directive("where is notes.md 🤔")
    assert cmd == "RUNTERM: find / -iname '*notes.md*' 2>/dev/null | head -20"


@pytest.mark.parametrize(
    "text",
    [
        "is foo;rm running",
        "is $(whoami) installed",
        "list files in ~/x;reboot",
        "open file a b",
        "find the file named x' && echo pwned",
    ],
)
def test_unsafe_words_never_reach_a_shell_command(text):
    assert routing._deterministic_intent_to_directive(text) is None


def test_simple_system_questions_still_work_with_emoji():
    assert routing._deterministic_intent_to_directive("is ollama running 🤔") == (
        "RUNTERM: which ollama || dpkg -l | grep ollama || rpm -q ollama"
    )
    assert routing._deterministic_intent_to_directive("what's on port 8080 ✅") == (
        "RUNTERM: lsof -i :8080"
    )


def test_strip_emoji_for_intent():
    assert (
        routing.strip_emoji_for_intent("open the 🧰 toolbox ✅") == "open the toolbox"
    )
    assert routing.strip_emoji_for_intent("✌️ 👍🏿") == "✌️ 👍🏿"  # only emoji: kept
    assert routing.strip_emoji_for_intent("") == ""
