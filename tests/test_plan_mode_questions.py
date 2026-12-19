"""Plan mode answers plain questions; it still plans changes.

Regression (2026-12-19 clean-machine test): plan is the default mode on a
fresh install, and "What is 12 times 12? Answer with just the number." got a
two-model debate and a "Want me to go ahead?" plan letter instead of 144.
Oracle: plan mode's own contract in master_ai -- it plans CHANGES before they
happen, and outside auto mode every command still asks before it runs.
"""

import builtins

import pytest

import master_ai

QUESTIONS = [
    "What is 12 times 12? Answer with just the number.",
    "What files are in this folder?",
    "how many public repos do I have",
    "Why did the last test fail?",
]
CHANGES = [
    "Can you build me a landing page?",
    "delete the old logs",
    "What if you rename load_config to load_settings everywhere?",
    "Could you fix the failing test?",
    "install ripgrep for me",
    "Refactor the router into two files",
]


@pytest.mark.parametrize("text", QUESTIONS)
def test_questions_skip_the_plan(text):
    assert master_ai._plan_mode_answers_directly(text)


@pytest.mark.parametrize("text", CHANGES)
def test_requests_to_change_something_still_get_a_plan(text):
    assert not master_ai._plan_mode_answers_directly(text)


def test_in_plan_mode_a_command_still_asks_before_running(tmp_path, monkeypatch):
    """The question path is safe because plan mode keeps the approval step:
    a declined command does not run."""
    marker = tmp_path / "ran.txt"
    monkeypatch.setattr(master_ai, "MODE", "plan", raising=False)
    monkeypatch.setattr(builtins, "input", lambda *a, **k: "n")
    monkeypatch.setattr(master_ai, "_safe_choice", lambda *a, **k: "n", raising=False)
    monkeypatch.chdir(tmp_path)
    master_ai.confirm_run(f"touch {marker}")
    assert not marker.exists()
