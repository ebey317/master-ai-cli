"""One place for Sensei's logo and status icons, so they sit in the same spot.

Layout contract (every line that starts with an icon):

    <2-space indent><icon, padded to a 2-column cell><1 space> text

The text column is therefore always the same. Wide emoji (the ninja) fill the
cell themselves; narrow marks (● ✓ ·) are padded to match, so a column of mixed
icons still lines up.
"""

from __future__ import annotations

import re
import shutil
import unicodedata

NINJA = "🥷"
INDENT = "  "
CELL = 2
GAP = "  "
LABEL_WIDTH = 9  # RAN / FOUND / BLOCKED / auto-flow all pad to this


# Columns the Sensei TUI chat frame takes away from the terminal (border +
# scrollbar). master_ai sets this to 4 when the TUI starts; the TUI re-wraps any
# line wider than (terminal - 4) back to the left edge, which scattered the
# layout (2026-12-12 screenshot), so every width here must respect it.
FRAME_OVERHEAD = 0


def screen_width() -> int:
    return max(20, shutil.get_terminal_size((100, 24)).columns - FRAME_OVERHEAD)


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


LOGOS = ("🥷", "🥋")  # only these sit in the logo column (2026-12-12, Lijah)


def step_indent() -> str:
    """Indent for every non-logo icon: one step in, where the logo line's
    text starts, so all of them share one column."""
    return " " * (len(INDENT) + CELL + len(GAP))


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _wrap(text: str, room: int) -> list[str]:
    """Word-wrap to `room` visible columns. Colour codes ride along with the
    words and never count toward the width."""
    out: list[str] = []
    for para in text.split("\n"):
        line, used = "", 0
        for word in para.split(" "):
            w = cols(_ANSI.sub("", word))
            if line and used + 1 + w > room:
                out.append(line)
                line, used = word, w
            else:
                line = f"{line} {word}" if line else word
                used = used + 1 + w if used else w
        out.append(line)
    return out


def tag(
    icon: str,
    text: str = "",
    indent: str | None = None,
    colour: str = "",
    width: int | None = None,
) -> str:
    """An icon line: indent, icon cell, gap, text.

    The ninja and the gi go in the logo column; every other icon goes one step
    in (step_indent), so all of those line up with each other. If the text is
    longer than one line (an explicit newline or the terminal edge), every
    extra line starts exactly under the first line's text, never back at the
    left edge. `colour` paints only the icon."""
    if indent is None:
        indent = INDENT if icon in LOGOS else step_indent()
    pad = " " * max(CELL - cols(icon), 0)
    painted = f"{colour}{icon}\x1b[0m" if colour else icon
    head = f"{indent}{painted}{pad}"
    if not text:
        return head
    hang = " " * (len(indent) + CELL + len(GAP))
    w = width or screen_width()
    lines = _wrap(text, max(w - len(hang) - 1, 20))
    return f"{head}{GAP}{lines[0]}" + "".join(f"\n{hang}{ln}" for ln in lines[1:])


def label(word: str) -> str:
    """A status word padded so the details after it line up."""
    return f"{word:<{LABEL_WIDTH}} "  # always at least one space before details


def text_column(indent: str = INDENT) -> int:
    """Column where a logo line's text starts."""
    return len(indent) + CELL + len(GAP)


def step_text_column() -> int:
    """Column where a non-logo icon line's text starts."""
    return len(step_indent()) + CELL + len(GAP)


# ── Tool steps (2026-12-19, Lijah) ───────────────────────────────────────
# One clean line per tool step, in his own icons, with the result tucked
# under it: replaces the generic "[thinking: SEARCH — ...]" brackets.
#
#     🌐  Search    best self-improving agent harness
#         ⎿  5 results
#
# Change an icon here and every tool step follows. Every icon is a plain
# wide emoji (no U+FE0F selector), so all terminals draw it two columns
# wide and the names line up.
TOOL_STEPS: dict[str, tuple[str, str]] = {
    "SEARCH": ("🌐", "Search"),
    "FETCH": ("🌍", "Read page"),
    "READURL": ("🌍", "Read page"),
    "BROWSER": ("🧭", "Browser"),
    "RUN": ("⚡", "Run"),
    "RUNTERM": ("⚡", "Terminal"),
    "READ": ("📜", "Read"),
    "EDIT": ("📝", "Edit"),
    "CREATE": ("✨", "Create"),
    "TASK_ADD": ("📌", "Task"),
    "TASK_DONE": ("✅", "Done"),
}
TOOL_RESULT_MARK = "⎿"
_DIM = "\x1b[2m"
_BOLD = "\x1b[1m"
_RESET = "\x1b[0m"


def tool_step(kind: str, target: str = "", width: int | None = None) -> str:
    """The line that says a tool is starting: icon, its name, what it acts on.
    The target is cut to one line so a long command never floods the chat."""
    base = "BROWSER" if kind.startswith("BROWSER") else kind
    icon, name = TOOL_STEPS.get(base, ("🥷", kind.replace("_", " ").title()))
    w = width or screen_width()
    room = max(w - step_text_column() - len(label(name)) - 2, 12)
    flat = " ".join(str(target or "").split())
    if cols(flat) > room:
        cut = ""
        for ch in flat:
            if cols(cut + ch) > room - 1:
                break
            cut += ch
        flat = cut + "…"
    return tag(icon, f"{_BOLD}{label(name)}{_RESET}{_DIM}{flat}{_RESET}", width=w)


def tool_result(summary: str, ok: bool = True) -> str:
    """The short line under a tool step: what came back, in a few words."""
    colour = _DIM if ok else "\x1b[31m"
    return f"{' ' * step_text_column()}{colour}{TOOL_RESULT_MARK}  {summary}{_RESET}"


def search_summary(results: str) -> str:
    """'5 results' from web_search() text, or its own short failure line."""
    text = str(results or "").strip()
    if not text:
        return "no results"
    if text.lower().startswith("search unavailable"):
        return text.splitlines()[0][:80]
    n = len(re.findall(r"(?m)^\s*\d+\.\s", text))
    if n:
        return f"{n} result" + ("" if n == 1 else "s")
    return f"{len(text.splitlines())} lines"
