"""One place for Sensei's logo and status icons, so they sit in the same spot.

Layout contract (every line that starts with an icon):

    <2-space indent><icon, padded to a 2-column cell><1 space> text

The text column is therefore always the same. Wide emoji (the ninja) fill the
cell themselves; narrow marks (● ✓ ·) are padded to match, so a column of mixed
icons still lines up.
"""

from __future__ import annotations

import unicodedata

NINJA = "🥷"
INDENT = "  "
CELL = 2
GAP = " "


def cols(text: str) -> int:
    """Terminal columns a string occupies (wide emoji count as 2, combining
    marks and variation selectors as 0)."""
    n = 0
    for ch in text:
        if unicodedata.combining(ch) or ch in "︎️‍":
            continue
        n += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return n


def cell(icon: str) -> str:
    """The icon padded out to the fixed 2-column icon cell."""
    return icon + " " * max(CELL - cols(icon), 0)


def tag(icon: str, text: str = "", indent: str = INDENT) -> str:
    """A status line: indent, icon cell, gap, text. Same text column always."""
    return (
        f"{indent}{cell(icon)}{GAP}{text}".rstrip() if text else f"{indent}{cell(icon)}"
    )


def text_column(indent: str = INDENT) -> int:
    return len(indent) + CELL + len(GAP)
