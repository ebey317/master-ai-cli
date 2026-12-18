"""Tests for the shared sub-agent status board and its renderers."""

import subagent_status as ss


def test_compact_status_lists_every_running_agent_with_state_bar_and_elapsed():
    ss.reset()
    a = ss.start("review auth path", activity="reading tests", progress=0.25)
    b = ss.start("fix lint errors", activity="editing files", progress=0.5)
    ss.update(a, state="thinking", activity="waiting for model")
    ss.update(b, state="working", activity="editing files")

    lines = ss.render_status_lines(140)
    assert lines[0].startswith("SUBAGENTS · 2 running")
    body = "\n".join(lines[1:])
    assert "review auth path" in body
    assert "fix lint errors" in body
    assert "thinking" in body and "working" in body
    assert "25%" in body and "50%" in body
    assert "██" in body and "░" in body
    # Elapsed is present, even when zero.
    assert "0s" in body


def test_finished_agents_leave_the_compact_but_remain_in_expanded_view():
    ss.reset()
    key = ss.start("old task", activity="done", progress=1.0)
    ss.finish(key, ok=True, detail="all tests passed")
    assert ss.running() == []
    assert ss.render_status_lines(120) == []

    expanded = "\n".join(ss.render_expanded(120))
    assert "old task" in expanded
    assert "all tests passed" in expanded
    assert "recent" in expanded


def test_format_bar_and_elapsed_are_bounded_and_readable():
    assert ss.format_bar(0.0) == "░" * 10
    assert ss.format_bar(1.0) == "█" * 10
    assert ss.format_elapsed(0) == "0s"
    assert ss.format_elapsed(59) == "59s"
    assert ss.format_elapsed(60) == "1:00"
    assert ss.format_elapsed(3661) == "1:01:01"
