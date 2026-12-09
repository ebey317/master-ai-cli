"""Scrolling moves the visible chat by exactly what was asked, and never past the ends."""

import os
import sys

os.environ.setdefault("SENSEI_MOUSE", "1")
sys.path.insert(0, os.path.dirname(__file__))

import pytest
from prompt_toolkit.output import DummyOutput

from sensei_tui import SenseiApp

HEIGHT = 20  # rows the chat window shows in these tests


@pytest.fixture
def chat():
    app = SenseiApp()
    app._app.output = DummyOutput()
    for i in range(200):
        app.write(f"line {i:03d}\n")
    app._render_output()
    app._output_render_lines = 200
    # Give the window a known size, as a real render would.
    app._output_window.render_info = type(
        "Info", (), {"window_height": HEIGHT, "vertical_scroll": 0}
    )()
    return app


def _top_row(app):
    """First chat line on screen after the next paint."""
    app._get_output_cursor()
    return app._output_window.vertical_scroll


def test_each_notch_moves_the_view_by_exactly_that_many_lines(chat):
    assert _top_row(chat) == 200 - HEIGHT  # resting at the latest lines
    for step in (3, 3, 1, 5):
        before = _top_row(chat)
        chat._request_scroll(step)
        chat._wait_scroll_settled()
        assert _top_row(chat) == before - step


def test_scrolling_past_the_top_stops_at_the_first_line(chat):
    chat._request_scroll(10_000)
    chat._wait_scroll_settled()
    assert _top_row(chat) == 0
    # one notch down must move at once, not burn through an invisible overshoot
    chat._request_scroll(-3)
    chat._wait_scroll_settled()
    assert _top_row(chat) == 3


def test_scrolling_past_the_bottom_stops_at_the_latest_line(chat):
    chat._request_scroll(-50)
    chat._wait_scroll_settled()
    assert _top_row(chat) == 200 - HEIGHT


def test_the_cursor_always_sits_on_a_visible_row(chat):
    for offset in (0, 7, 100, 180):
        chat._scroll_to(offset)
        chat._wait_scroll_settled()
        top = _top_row(chat)
        y = chat._get_output_cursor().y
        assert top <= y < top + HEIGHT
