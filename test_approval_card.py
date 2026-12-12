"""The approval card is loud, framed, and never wider than the panel."""

import re

import glyphs
import thread_style as ts

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _card(**kw):
    return ts.approval_card(
        "Private content",
        [
            "Your message would send private content to the cloud (opencode).",
            "Why it's private: private term: /home/elijah/projects/master-ai-context/CONFIGS/triage_emails.py",
        ],
        [
            ("y", "Yes, send once"),
            ("a", "Always this session"),
            ("n", "No, keep it local"),
        ],
        **kw,
    )


def test_card_rings_the_bell_and_says_approval_needed():
    out = _card(width=70)
    assert out.startswith("\a")
    assert "APPROVAL NEEDED" in ANSI.sub("", out)


def test_every_card_line_is_framed_and_the_same_width():
    rows = [ANSI.sub("", r) for r in _card(width=60, bell=False).split("\n") if r]
    widths = {glyphs.cols(r) for r in rows}
    assert len(widths) == 1 and widths.pop() <= 60
    assert rows[0].strip().startswith("╭") and rows[-1].strip().startswith("╰")
    assert all(r.strip()[0] == "│" and r.strip()[-1] == "│" for r in rows[1:-1])


def test_a_long_path_is_kept_inside_the_frame():
    text = ANSI.sub("", _card(width=50, bell=False))
    assert "triage_emails.py" in text.replace("\n", "").replace("│", "").replace(
        " ", ""
    )
