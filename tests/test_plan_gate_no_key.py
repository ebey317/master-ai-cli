"""A user with no OpenRouter key must still be able to plan; a broken judge still blocks."""

import plan_jev_gate as g


def test_no_judge_key_skips_the_gate_and_keeps_the_plan(monkeypatch):
    monkeypatch.setitem(g.run_jev_gate.__globals__, "jev_api_key", lambda: None)
    monkeypatch.delenv("PLAN_JEV_GATE", raising=False)
    report = g.run_jev_gate(
        "write a note to my landlord", "1. Draft the note\n2. Save it"
    )
    assert report["gate"] == "skipped"
    assert report["passed"] is None
    assert "Draft the note" in report["annotated_plan"]
    assert "second opinion" in report["annotated_plan"]


def test_judge_with_a_key_that_fails_still_blocks(monkeypatch):
    monkeypatch.setitem(g.run_jev_gate.__globals__, "jev_api_key", lambda: "present")
    monkeypatch.setitem(g.run_jev_gate.__globals__, "ask_jev_nouls", lambda state: None)
    report = g.run_jev_gate("task", "1. do it")
    assert report["gate"] == "blocked"
    assert report["passed"] is False
