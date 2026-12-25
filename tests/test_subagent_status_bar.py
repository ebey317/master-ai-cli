"""The running-agents bar above Sensei's input box.

2026-12-24, Lijah: "you have dots that's saying you're sending agents to do
stuff with a task and has a token spin on the other side. like i don't have
that." What Claude Code, Codex and OpenCode show for background work: one
line per running agent with a spinner, what it is doing, how long it has
run and about how many tokens it has used. Sensei kept a board of running
sub-agents but never drew it in the TUI.
"""

import asyncio

import pytest
from prompt_toolkit.application.current import set_app
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition
from prompt_toolkit.output import DummyOutput

import delegate_runner as dr
import master_ai
import subagent_status as ss
from sensei_tui import SenseiApp

NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def clean_board():
    ss.reset()
    yield
    ss.reset()


def _board_with(*names):
    board = ss.SubagentStatusBoard()
    keys = [board.start(n, activity="starting") for n in names]
    for k in keys:
        board._items[k].started_at = NOW - 101  # 1:41 ago
    return board, keys


def test_one_line_per_running_agent_with_its_time_and_tokens():
    board, (research, finder, old) = _board_with(
        "Research cold-flow improvers for biodiesel", "file_finder grep:token", "old"
    )
    board.update(research, activity="turn 3: SEARCH cloud point", add_tokens=3140)
    board.finish(old)

    lines = ss.render_bar_lines(110, now=NOW, board=board)

    assert len(lines) == 2  # the finished one is gone
    first, second = lines
    assert "Research cold-flow improvers" in first
    assert "1:41" in first and "~3.1k tokens" in first
    assert "turn 3: SEARCH cloud point" in first
    assert "file_finder grep:token" in second and "1:41" in second
    assert first[0] in ss.SPINNER
    # Columns line up whether or not tokens are known yet.
    assert first.index("1:41") == second.index("1:41")


def test_the_spinner_moves_with_time():
    board, _ = _board_with("research")
    a = ss.render_bar_lines(80, now=NOW, board=board)[0][0]
    b = ss.render_bar_lines(80, now=NOW + 0.125, board=board)[0][0]
    assert a != b


def test_nothing_running_means_no_bar():
    assert ss.render_bar_lines(80, now=NOW, board=ss.SubagentStatusBoard()) == []


def test_more_than_four_agents_says_how_many_more():
    board, _ = _board_with(*[f"agent {i}" for i in range(6)])
    lines = ss.render_bar_lines(100, now=NOW, board=board)
    assert len(lines) == 4
    assert "+ 3 more running" in lines[-1]


def test_tokens_add_up_across_turns():
    board, (key,) = _board_with("research")
    board.update(key, add_tokens=1200)
    board.update(key, add_tokens=800)
    assert board.running()[0].tokens == 2000


def test_a_delegated_run_counts_what_each_turn_sent_and_got_back(monkeypatch):
    monkeypatch.setattr(master_ai, "PINNED_MODEL", None)
    monkeypatch.setattr(master_ai, "DEFAULT_LOCAL_MODEL", "local:test")
    replies = iter(["RUN: ls", "DONE: found it"])
    expected = []

    def fake_ask(history, model=None, timeout=None):
        reply = next(replies)
        sent = sum(len(str(m.get("content") or "")) for m in history)
        expected.append(int((sent + len(reply)) / 3.6))
        return reply

    results = iter([None, "found it"])
    monkeypatch.setattr(master_ai, "CHARS_PER_TOKEN", 3.6)
    monkeypatch.setattr(master_ai, "ask_local_stream", fake_ask)
    monkeypatch.setattr(
        master_ai,
        "process_reply",
        lambda reply, history, streamed=False, continue_after_tools=False: next(
            results
        ),
    )

    dr.run_subagent("local: find the token file", max_turns=3)

    item = ss.snapshot(include_finished=True)[-1]
    assert len(expected) == 2
    assert item.tokens == sum(expected) > 0


def _screen(app, cols=120, rows=40):
    """Draw the real Sensei screen into memory, the way a repaint does."""
    screen = Screen()

    async def draw():  # some controls need a running event loop to draw
        with set_app(app._app):
            app._app.layout.container.write_to_screen(
                screen,
                MouseHandlers(),
                WritePosition(xpos=0, ypos=0, width=cols, height=rows),
                parent_style="",
                erase_bg=False,
                z_index=None,
            )

    asyncio.run(draw())
    return [
        "".join(screen.data_buffer[y][x].char for x in range(cols)).rstrip()
        for y in range(rows)
    ]


def test_the_bar_is_drawn_above_the_input_box_only_while_an_agent_runs():
    app = SenseiApp()
    app._app.output = DummyOutput()
    key = ss.start("Research cold-flow improvers", activity="turn 2: SEARCH")

    shown = _screen(app)
    row = next((i for i, l in enumerate(shown) if "Research cold-flow" in l), None)
    assert row is not None, "the running agent is not on screen"
    assert "turn 2: SEARCH" in shown[row]
    # Inside the input panel: the input row (the 🥷 prompt) is right below it,
    # with only the MODE/MODEL status row in between.
    input_row = next(i for i, l in enumerate(shown) if i > row and "🥷" in l)
    assert input_row - row <= 2

    ss.finish(key)
    assert not any("Research cold-flow" in l for l in _screen(app))
