"""Tool steps in the CLI thread (2026-12-19, Lijah: the "[thinking: SEARCH]"
lines were generic and ugly, and SEARCH lines were printed as if they were
Sensei's answer). Drives the real master_ai.process_reply with a fake web
search and checks what lands on screen and what is drawn as the reply."""

import re

import pytest

import master_ai

ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture()
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    drawn = []
    monkeypatch.setattr(
        master_ai, "web_search", lambda q: f"[Search]\n1. one for {q}\n2. two\n3. three"
    )
    monkeypatch.setattr(
        master_ai,
        "render_reply",
        lambda text, prefix=None, suffix=None: drawn.append(text),
    )

    def go(reply):
        history = [{"role": "system", "content": "s"}]
        master_ai.process_reply(reply, history, continue_after_tools=True)
        return ANSI.sub("", capsys.readouterr().out), drawn, history

    return go


def test_search_shows_one_clean_step_with_its_result(run):
    out, _, _ = run("SEARCH: best self-improving agent harness")
    assert "[thinking: SEARCH" not in out
    step = next(ln for ln in out.splitlines() if "🌐" in ln)
    assert "search" in step and "best self-improving agent harness" in step
    assert "1. one for best self-improving agent harness" in out  # titles on rails
    assert "3 results" in out.splitlines()[-1] or "3 results" in out


def test_tool_lines_are_never_drawn_as_the_answer(run):
    _, drawn, history = run(
        "Let me look that up.\nSEARCH: best agent harness\nSEARCH: reddit agent harness"
    )
    assert drawn == ["Let me look that up."]
    # the searches still ran and went back to the model
    fed = " ".join(m["content"] for m in history)
    assert "best agent harness" in fed and "reddit agent harness" in fed


def test_prose_that_mentions_a_search_still_shows(run):
    _, drawn, _ = run("I did a quick search: nothing new came up.")
    assert drawn == ["I did a quick search: nothing new came up."]
