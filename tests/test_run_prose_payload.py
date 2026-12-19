"""A RUN payload that is an answer sentence must not execute (2026-12-19 web app bug)."""

import master_ai
import stt_server

LIVE_ANSWER = (
    "`gh` is installed at /home/elijah/.local/bin/gh, and the GitHub API call returned "
    "ebey317's repositories sorted by most recent push."
)
XML_WRAPPED = (
    "<tool_call><function=run><parameter=command>"
    + LIVE_ANSWER
    + "</parameter></function></tool_call>"
)


def _kinds(reply):
    acts = stt_server._api_parse_actions(
        reply, mode="auto", model="mimo-pro", source="pupil"
    )
    return [(a.get("kind"), a.get("target")) for a in acts]


def test_answer_wrapped_as_run_is_not_an_action():
    assert not [k for k, _ in _kinds(XML_WRAPPED) if k in ("RUN", "RUNTERM")]


def test_confirm_run_refuses_answer_text_without_running(monkeypatch):
    ran = []
    monkeypatch.setattr(master_ai, "run_command", lambda c, *a, **k: ran.append(c))
    assert master_ai.confirm_run(LIVE_ANSWER) is None
    assert ran == []


def test_real_commands_are_not_called_prose():
    for cmd in (
        "ls -la ~/projects",
        "curl -s https://api.github.com/users/x/repos | python3 -c 'import sys'",
        "cd /tmp && git status",
        "FOO=1 python3 -V",
        "echo The scan finished and found ninety two repos here",
        "for f in *.py; do wc -l $f; done",
        "nosuchtool --flag",
    ):
        assert master_ai._run_payload_is_prose(cmd) is None, cmd
    assert "RUN" in [k for k, _ in _kinds("RUN: ls -la ~/projects")]


def test_plain_sentence_payload_is_prose():
    assert master_ai._run_payload_is_prose(
        "The scan finished and found ninety two repos on this machine."
    )
