"""The TUI re-wrap keeps every extra line under the line's own text."""

import re

import sensei_tui as t

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_a_reply_line_wraps_under_its_text_and_keeps_the_gutter():
    line = "  \x1b[38;5;173m┊\x1b[0m   " + "word " * 30
    out = ANSI.sub("", t._ansi_word_wrap(line, 40)).split("\n")
    assert len(out) > 1
    assert all(l.startswith("  ┊   ") for l in out)
    assert all(t.get_cwidth(l) <= 40 for l in out)


def test_an_icon_line_wraps_under_its_text_not_the_left_edge():
    line = "      ●   RAN       " + "path/segment " * 10
    out = t._ansi_word_wrap(line, 50).split("\n")
    text_col = len("      ●   ")
    assert all(l.startswith(" " * text_col) and l[text_col] != " " for l in out[1:])


def test_plain_lines_and_explicit_newlines_still_work():
    assert t._ansi_word_wrap("short\nlines", 40) == "short\nlines"
    out = t._ansi_word_wrap("x " * 50, 20).split("\n")
    assert all(len(l) <= 20 for l in out)
