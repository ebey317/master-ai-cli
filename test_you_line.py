"""The user's prompt line: talking face in the logo column, bold, on a band."""

import re

import glyphs
import sensei_tui as t

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_prompt_has_the_talking_face_in_the_logo_column_and_fits_the_panel():
    out = t.you_line("can you tell me about mythos?", 60).split("\n")
    plain = ANSI.sub("", out[0])
    assert plain.startswith(glyphs.INDENT + t.YOU_ICON)
    assert "can you tell me about mythos?" in plain
    assert t.get_cwidth(plain) == 59  # band spans the panel, one column spare


def test_a_long_prompt_wraps_under_its_text_with_the_band_on_every_line():
    out = t.you_line("word " * 40, 50).split("\n")
    assert len(out) > 1
    for ln in out:
        assert ln.startswith(t._YOU_BAND)
        assert t.get_cwidth(ANSI.sub("", ln)) <= 49
    text_col = glyphs.text_column()
    assert all(ANSI.sub("", ln)[:text_col].strip() == "" for ln in out[1:])


def test_the_tui_rewrap_leaves_the_prompt_alone():
    line = t.you_line("hello there " * 12, 60)
    assert t._ansi_word_wrap(line, 60) == line
