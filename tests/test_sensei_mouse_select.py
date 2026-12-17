"""Drag, double-click and triple-click in the real Sensei chat pane copy text.

Oracle: the literal text written to the pane. The clipboard is captured at the
boundary (the xclip call is replaced), nothing else in SenseiApp is faked.
"""

import os
import sys

os.environ.setdefault("SENSEI_MOUSE", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import (
    MouseButton,
    MouseEvent,
    MouseEventType,
    MouseModifier,
)
from prompt_toolkit.output import DummyOutput

import sensei_tui
from sensei_tui import SenseiApp

LINE = "alpha beta gamma"


@pytest.fixture
def pane(monkeypatch):
    copied = []
    monkeypatch.setattr(
        sensei_tui, "_copy_to_clipboard", lambda t: copied.append(t) or True
    )
    app = SenseiApp()
    app._app.output = DummyOutput()
    app.write("first line\n")
    app.write(LINE + "\n")
    app.write("last line\n")
    app._render_output()  # what the renderer does each frame
    row = next(i for i, l in enumerate(app._sel_lines()) if l == LINE)
    return app, copied, row


def _ev(kind, row, col):
    return MouseEvent(
        position=Point(x=col, y=row),
        event_type=kind,
        button=MouseButton.LEFT,
        modifiers=frozenset([MouseModifier.SHIFT]) if False else frozenset(),
    )


def _send(app, kind, row, col):
    return app._output_control.mouse_handler(_ev(kind, row, col))


def test_drag_copies_exactly_the_dragged_text(pane):
    app, copied, row = pane
    _send(app, MouseEventType.MOUSE_DOWN, row, 6)
    _send(app, MouseEventType.MOUSE_MOVE, row, 9)
    _send(app, MouseEventType.MOUSE_UP, row, 9)
    assert copied == ["beta"]


def test_drag_shows_the_selection_highlighted_while_it_is_held(pane):
    app, _copied, row = pane
    _send(app, MouseEventType.MOUSE_DOWN, row, 0)
    _send(app, MouseEventType.MOUSE_MOVE, row, 4)
    frags = app._render_output()
    reversed_text = "".join(f[1] for f in frags if "reverse" in f[0])
    assert reversed_text == "alpha"


def test_plain_click_copies_nothing_and_clears_selection(pane):
    app, copied, row = pane
    _send(app, MouseEventType.MOUSE_DOWN, row, 3)
    _send(app, MouseEventType.MOUSE_UP, row, 3)
    assert copied == []
    assert app._sel_anchor is None


def test_double_click_copies_the_word_under_the_pointer(pane):
    app, copied, row = pane
    for _ in range(2):
        _send(app, MouseEventType.MOUSE_DOWN, row, 8)
        _send(app, MouseEventType.MOUSE_UP, row, 8)
    assert copied[-1] == "beta"


def test_triple_click_copies_the_whole_line(pane):
    app, copied, row = pane
    for _ in range(3):
        _send(app, MouseEventType.MOUSE_DOWN, row, 8)
        _send(app, MouseEventType.MOUSE_UP, row, 8)
    assert copied[-1] == LINE


def test_wheel_events_are_left_for_scrolling(pane):
    app, copied, row = pane
    assert _send(app, MouseEventType.SCROLL_UP, row, 0) is NotImplemented
    assert copied == []
