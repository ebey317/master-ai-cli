"""Regression: a chat that redraws forever must not grow memory forever.

Found in ~/.master_ai_memprobe.jsonl: Sensei reached 10-11 GB. prompt_toolkit
keeps a per-line height table keyed by the redraw counter; SafeFormattedTextControl
reuses the same layout object across redraws of an unchanged chat, so the table
gained one entry per chat line on EVERY frame and never shrank.
"""

import pytest

pytest.importorskip("prompt_toolkit")

from prompt_toolkit.application import Application
from prompt_toolkit.application.current import set_app
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.output import DummyOutput

import sensei_tui as t

LINES = 400


def _redraw(app, control, frames):
    """What Window does per frame: bump the counter, get content, measure every line."""
    for _ in range(frames):
        app.render_counter += 1
        content = control.create_content(100, 40)
        for i in range(content.line_count):
            content.get_height_for_line(i, 100, None)
    return control._last[2]


def test_redrawing_an_unchanged_chat_does_not_accumulate_height_entries():
    text = [("", f"line {i} " + "word " * 30 + "\n") for i in range(LINES)]
    with create_pipe_input() as inp:
        control = t.SafeFormattedTextControl(lambda: text)
        app = Application(
            layout=Layout(Window(control)), input=inp, output=DummyOutput()
        )
        with set_app(app):
            one_frame = len(_redraw(app, control, 1)._line_heights_cache)
            after = len(_redraw(app, control, 300)._line_heights_cache)
    # One frame's worth of entries is expected; 300 frames' worth is the leak.
    assert after <= one_frame * 3, f"height table grew {one_frame} -> {after}"


def test_heights_are_still_cached_within_a_frame_and_text_still_correct():
    text = [("", f"row {i}\n") for i in range(20)]
    with create_pipe_input() as inp:
        control = t.SafeFormattedTextControl(lambda: text)
        app = Application(
            layout=Layout(Window(control)), input=inp, output=DummyOutput()
        )
        with set_app(app):
            content = _redraw(app, control, 5)
            assert "row 3" in "".join(frag[1] for frag in content.get_line(3))
            assert len(content._line_heights_cache) >= 20  # this frame is cached
