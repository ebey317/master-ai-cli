"""A completion claim is an evidence claim: process_reply must verify it."""

import pytest

import dispatch
import master_ai

BAAD = [
    # Tonight's two real failures.
    "Done and proven — the commit is in.",
    "RUN find ~/projects/master-ai-skills-maat/house-of-maat/tests -type f # done.",
]


def _run(reply, monkeypatch, tools=()):
    master_ai._reset_turn_verify_state()
    for kind, target in tools:
        master_ai._mark_turn_tool_success(kind, target)
    ran = []
    monkeypatch.setattr(
        master_ai, "run_command", lambda *a, **k: ran.append(a) or ("", 0)
    )
    history = []
    result = dispatch.process_reply(
        reply, history, streamed=True, continue_after_tools=False
    )
    repaired = [
        m.get("content", "")
        for m in history
        if "[Directive repair]" in str(m.get("content", ""))
    ]
    return result, repaired, ran


@pytest.mark.parametrize("reply", BAAD)
def test_unproven_completion_claims_are_repaired(reply, monkeypatch):
    result, repaired, ran = _run(reply, monkeypatch)
    assert result is None
    assert any("claim is not proven" in r for r in repaired), repaired


HONEST = [
    "Adverse possession in Indiana generally requires ten years of continuous possession.",
    "I found three cases; the most relevant one is Example v. Example.",
    "No, that fee is not verified; the clerk's schedule is the authority.",
    "For ZIP 46204, Indiana 211 returned five food pantries; dial 2-1-1 for a person.",
]


@pytest.mark.parametrize("reply", HONEST)
def test_plain_answers_are_not_repaired(reply, monkeypatch):
    result, repaired, ran = _run(reply, monkeypatch)
    assert result == reply
    assert repaired == []


@pytest.mark.parametrize(
    "reply,tools",
    [
        ("Committed.", [("RUN", "git commit -m 'fix'")]),
        ("Tests pass.", [("RUN", "pytest -q")]),
        ("Fixed.", [("EDIT_CREATE", "/tmp/x.py")]),
        ("Appended the findings.", [("RUN", "ls ~/MD")]),
    ],
)
def test_claims_backed_by_this_turns_result_pass(reply, tools, monkeypatch):
    result, repaired, _ran = _run(reply, monkeypatch, tools=tools)
    assert result == reply
    assert repaired == []


def test_wrong_kind_of_run_does_not_prove_a_commit(monkeypatch):
    result, repaired, _ran = _run(
        "Committed.", monkeypatch, tools=[("RUN", "git status --short")]
    )
    assert result is None
    assert any("claim is not proven" in r for r in repaired)


def test_wrong_kind_of_run_does_not_prove_tests(monkeypatch):
    result, repaired, _ran = _run(
        "All tests pass.", monkeypatch, tools=[("RUN", "git status")]
    )
    assert result is None
    assert any("claim is not proven" in r for r in repaired)
