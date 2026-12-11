"""2026-11-05 (Lijah): Sensei must NOT drop into plan/execute/critique 'agent mode'
on an ordinary message. The loop runs only on an explicit `agent: <task>`."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import master_ai


def test_ordinary_message_does_not_route_to_agent_loop():
    # The loop's only entry gate is the `agent:` prefix. An ordinary message,
    # even a multi-step one, extracts no agent task, so the loop never runs.
    for text in (
        "please fix the bug in foo.py, then run the tests and commit",
        "write a plan, execute each step, then critique the result",
        "do three things: clean, build, and deploy",
    ):
        assert master_ai._extract_prefixed_payload(text, ("agent:",)) is None


def test_explicit_agent_prefix_runs_the_agent_loop(monkeypatch):
    monkeypatch.setattr(
        master_ai,
        "_loop_ai",
        lambda prompt, history=None, max_tokens=600: (
            "1. Check the route" if "Break this task" in prompt else "DONE\nok"
        ),
    )
    monkeypatch.setattr(master_ai, "handle", lambda step, history: "checked")
    monkeypatch.setattr(master_ai, "_audit", lambda kind, detail: None)

    task = master_ai._extract_prefixed_payload(
        "agent: fix the bug in foo.py", ("agent:",)
    )
    assert task == "fix the bug in foo.py"

    history = []
    result = master_ai.handle_loop_task(task, history)
    assert "Loop complete" in result
    assert history[-1]["content"] == result
