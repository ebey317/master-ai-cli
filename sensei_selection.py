"""Mouse text selection for the Sensei chat pane (pure logic, no terminal).

prompt_toolkit's FormattedTextControl has no selection of its own, and
capturing the mouse stops the terminal's native drag-select. These helpers
let the TUI do its own: map a drag onto the rendered text, show it
highlighted, and hand the plain text to the clipboard.

Positions are (row, col): row = index of the logical line (split on "\n"),
col = display column, which differs from the character index when a line has
wide characters (emoji, CJK). All conversions here go through display width.
"""

from __future__ import annotations

import re

from prompt_toolkit.utils import get_cwidth

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def col_to_index(line: str, col: int) -> int:
    """Character index whose cell contains display column ``col`` (clamped)."""
    if col <= 0:
        return 0
    used = 0
    for i, ch in enumerate(line):
        used += get_cwidth(ch)
        if used > col:
            return i
    return len(line)


def _ordered(a, b):
    return (a, b) if a <= b else (b, a)


def selected_text(lines: list[str], a: tuple[int, int], b: tuple[int, int]) -> str:
    """Plain text between two (row, col) points, either order, inclusive of
    the cell under the end point. Trailing spaces on each line are dropped
    so a pasted block is not padded."""
    if not lines:
        return ""
    (r1, c1), (r2, c2) = _ordered(a, b)
    r1 = max(0, min(r1, len(lines) - 1))
    r2 = max(0, min(r2, len(lines) - 1))
    out = []
    for r in range(r1, r2 + 1):
        line = lines[r]
        start = col_to_index(line, c1) if r == r1 else 0
        end = col_to_index(line, c2) + 1 if r == r2 else len(line)
        out.append(line[start:end].rstrip())
    return "\n".join(out).strip("\n")


def word_bounds(line: str, col: int) -> tuple[int, int] | None:
    """(start_col, end_col) of the word under display column ``col``."""
    idx = col_to_index(line, col)
    if idx >= len(line) or line[idx].isspace():
        return None
    s = idx
    while s > 0 and not line[s - 1].isspace():
        s -= 1
    e = idx
    while e + 1 < len(line) and not line[e + 1].isspace():
        e += 1
    start_col = sum(get_cwidth(ch) for ch in line[:s])
    end_col = sum(get_cwidth(ch) for ch in line[:e])
    return start_col, end_col


def highlight(fragments, a: tuple[int, int], b: tuple[int, int]):
    """Return fragments with a reverse-video style on the selected cells.

    ``fragments`` is prompt_toolkit formatted text as (style, text) pairs
    (extra tuple members such as mouse handlers are preserved)."""
    (r1, c1), (r2, c2) = _ordered(a, b)
    out = []
    row = col = 0
    for frag in fragments:
        style, text = frag[0], frag[1]
        rest = frag[2:]
        newlines = text.count("\n")
        # Fast path: a fragment wholly above or below the selected rows is
        # passed through untouched (long chat histories repaint on every
        # mouse-move during a drag).
        if row + newlines < r1 or row > r2:
            out.append(frag)
            if newlines:
                row += newlines
                col = sum(get_cwidth(ch) for ch in text.rsplit("\n", 1)[1])
            else:
                col += sum(get_cwidth(ch) for ch in text)
            continue
        buf = ""
        buf_sel = None
        for ch in text:
            if ch == "\n":
                if buf:
                    out.append((style + (" reverse" if buf_sel else ""), buf, *rest))
                    buf, buf_sel = "", None
                out.append((style, ch, *rest))
                row, col = row + 1, 0
                continue
            w = get_cwidth(ch)
            inside = (row, col) >= (r1, c1) and (row, col) <= (r2, c2)
            if buf and inside != buf_sel:
                out.append((style + (" reverse" if buf_sel else ""), buf, *rest))
                buf = ""
            buf_sel = inside
            buf += ch
            col += w
        if buf:
            out.append((style + (" reverse" if buf_sel else ""), buf, *rest))
    return out
