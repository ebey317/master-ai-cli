"""Tool calls drawn the way the Hermes TUI draws them.

    ● run  git status
    ├─ On branch main
    ├─ … +9 more lines
    └─ ✓ exit 0 · 0.4s · 12 lines

A marker + verb + target when the call starts, a few output lines on tree
rails (collapsed, with the count of what was left out), and one result line
with a check or cross, the exit code and the time. Pure string functions.
"""

from __future__ import annotations

import re

import glyphs

RESET = "\x1b[0m"
TOOL = "\x1b[38;5;173m"  # the brand accent, like the thread gutter
MUTED = "\x1b[38;5;245m"
FAINT = "\x1b[38;5;240m"
OK = "\x1b[38;5;114m"
BAD = "\x1b[38;5;203m"
VERB = "\x1b[1;38;5;252m"

SUCCESS_LINES = 4
# rails sit under the tool-call marker, which is one step in (glyphs.step_indent)
RAIL = glyphs.step_indent()
FAILURE_LINES = 10
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def visible(text: str) -> str:
    return _ANSI.sub("", text)


def fmt_seconds(s: float) -> str:
    if s >= 60:
        m, sec = divmod(int(round(s)), 60)
        return f"{m}m {sec}s"
    return f"{s:.1f}s"


def _width(width: int | None) -> int:
    return width or glyphs.screen_width()


def _fit(text: str, room: int) -> str:
    return text if len(text) <= room else text[: max(room - 1, 1)] + "…"


def start(verb: str, target: str, width: int | None = None, colorize=None) -> str:
    """Header printed the moment the call begins. `colorize` (e.g. the shell
    syntax colouring) runs after the target is cut to fit, so colour codes
    never count toward the width."""
    room = _width(width) - glyphs.step_text_column() - glyphs.LABEL_WIDTH - 3
    shown = _fit(" ".join((target or "").split()), room)
    if colorize:
        shown = colorize(shown)
    return "\n" + glyphs.tag(
        "●", f"{VERB}{glyphs.label(verb)}{RESET}{shown}", colour=TOOL
    )


def finish(
    verb: str,
    output: str,
    ok: bool,
    exit_code: int | None,
    seconds: float,
    note: str = "",
    width: int | None = None,
) -> str:
    """Collapsed output on rails + the result line."""
    w = _width(width)
    rail_room = w - len(RAIL) - 8
    rows = [r for r in (output or "").splitlines() if r.strip()]
    keep = SUCCESS_LINES if ok else FAILURE_LINES
    shown = rows[:keep]
    out: list[str] = []
    for r in shown:
        out.append(
            f"{RAIL}{FAINT}├─{RESET} {MUTED}{_fit(r.rstrip(), rail_room)}{RESET}"
        )
    left = len(rows) - len(shown)
    if left > 0:
        out.append(
            f"{RAIL}{FAINT}├─{RESET} {FAINT}… +{left} more line{'s' if left != 1 else ''}{RESET}"
        )
    mark, colour = ("✓", OK) if ok else ("✗", BAD)
    bits = []
    if note:
        bits.append(note)
    elif exit_code is not None:
        bits.append(f"exit {exit_code}")
    bits.append(fmt_seconds(seconds))
    if rows:
        bits.append(f"{len(rows)} line{'s' if len(rows) != 1 else ''}")
    result = _fit(" · ".join(bits), rail_room - 2)
    out.append(f"{RAIL}{FAINT}└─{RESET} {colour}{mark}{RESET} {MUTED}{result}{RESET}")
    return "\n".join(out)
