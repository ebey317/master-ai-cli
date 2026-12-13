"""The browser box in the thread (2026-12-13)."""

import io

from PIL import Image
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.utils import get_cwidth

import browser_box
import headless_browser
import master_ai
import sensei_tui

RED, BLUE = (200, 0, 0), (0, 0, 200)


def _png(w=40, h=20):
    """Top half red, bottom half blue."""
    img = Image.new("RGB", (w, h), BLUE)
    img.paste(Image.new("RGB", (w, h // 2), RED), (0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _visible(line):
    return get_cwidth(sensei_tui._ANSI_ESCAPE_RE.sub("", line))


def test_picture_is_exact_width_and_keeps_the_colours():
    rows = browser_box.picture(_png(), 20)
    assert all(_visible(r) == 20 for r in rows)
    assert "38;2;200;0;0" in rows[0]  # top of the image: red
    assert "48;2;0;0;200" in rows[-1]  # bottom of the image: blue


def test_every_box_line_fits_the_panel_so_nothing_rewraps():
    width, indent = 72, "      "
    box = browser_box.render(_png(), "A title", "https://x.y/z", width, indent)
    assert all(_visible(ln) <= width for ln in box.split("\n"))
    # Sensei's own word-wrap leaves the picture untouched
    assert sensei_tui._ansi_word_wrap(box, width) == box


def test_sensei_screen_library_reads_the_colours():
    """prompt_toolkit (Sensei's TUI) must turn the escapes into real
    foreground/background colours, not print them as junk."""
    box = browser_box.render(_png(), "T", "https://x.y", 60)
    styles = " ".join(s for s, _t in to_formatted_text(ANSI(box)))
    assert "#c80000" in styles and "bg:#0000c8" in styles
    text = "".join(t for _s, t in to_formatted_text(ANSI(box)))
    assert "\x1b" not in text and "▀" in text


def test_frame_is_handed_over_once(monkeypatch):
    headless_browser.LAST_FRAME.update(png=b"x", url="u", title="t", path="p", ts=1)
    assert headless_browser.take_frame()["url"] == "u"
    assert headless_browser.take_frame() == {}  # no new step, no redraw


def test_show_box_draws_the_newest_frame(monkeypatch, capsys):
    monkeypatch.setattr(
        headless_browser,
        "take_frame",
        lambda: {
            "png": _png(),
            "title": "AOL",
            "url": "https://aol.com",
            "path": "/tmp/f.png",
        },
    )
    master_ai._show_browser_box()
    out = capsys.readouterr().out
    assert "AOL" in out and "https://aol.com" in out and "file:///tmp/f.png" in out


def test_show_box_is_silent_without_a_frame(monkeypatch, capsys):
    monkeypatch.setattr(headless_browser, "take_frame", lambda: {})
    master_ai._show_browser_box()
    assert capsys.readouterr().out == ""
