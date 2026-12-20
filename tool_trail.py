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
# 2026-12-12 collapsible tool calls. In the TUI (FOLDS = True, set when it
# starts) a long result is printed twice, short and full, between marker
# lines; the TUI draws one of them and Ctrl+O switches every fold at once.
# Plain terminals never see markers: they get the short view only.
FOLDS = False
FOLD_START, FOLD_SWAP, FOLD_END = "\ue000", "\ue001", "\ue002"
EXPANDED_MAX = 200
_FOLD_RE = re.compile("\ue000\n(.*?)\n\ue001\n(.*?)\n\ue002", re.S)
_STRAY_RE = re.compile("^[\ue000\ue001\ue002]\n?", re.M)


def apply_folds(text: str, expanded: bool) -> str:
    """Pick the short or the full body of every fold; drop stray markers
    (a fold whose start was trimmed off the top of the buffer)."""
    if "\ue000" not in text and "\ue001" not in text and "\ue002" not in text:
        return text
    text = _FOLD_RE.sub(lambda m: m.group(2 if expanded else 1), text)
    return _STRAY_RE.sub("", text)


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


# 2026-12-19 (Lijah): every tool had the same generic "●". Each now has its
# own icon; change one here and every call of that tool follows. All are
# plain wide emoji (no U+FE0F selector) so every terminal lines them up.
ICONS = {
    "run": "⚡",
    "terminal": "⚡",
    "search": "🌐",
    "page": "🌍",
    "browser": "🧭",
    "read": "📜",
    "edit": "📝",
    "create": "✨",
    "task": "📌",
    "done": "✅",
}


def icon_for(verb: str) -> str:
    return ICONS.get((verb or "").strip().lower(), "●")


def search_titles(results: str) -> list[str]:
    """The numbered result titles from web_search() text ("1. Title")."""
    return [
        ln.strip()
        for ln in str(results or "").splitlines()
        if re.match(r"\s*\d+\.\s", ln)
    ]


def start(verb: str, target: str, width: int | None = None, colorize=None) -> str:
    """Header printed the moment the call begins. `colorize` (e.g. the shell
    syntax colouring) runs after the target is cut to fit, so colour codes
    never count toward the width."""
    room = _width(width) - glyphs.step_text_column() - glyphs.LABEL_WIDTH - 3
    shown = _fit(" ".join((target or "").split()), room)
    if colorize:
        shown = colorize(shown)
    return "\n" + glyphs.tag(
        icon_for(verb), f"{VERB}{glyphs.label(verb)}{RESET}{shown}", colour=TOOL
    )


def finish(
    verb: str,
    output: str,
    ok: bool,
    exit_code: int | None,
    seconds: float,
    note: str = "",
    width: int | None = None,
    count_lines: bool = True,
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
        hint = f" · {RESET}{VERB}ctrl+o{RESET}{MUTED} to show" if FOLDS else ""
        out.append(
            f"{RAIL}{FAINT}├─{RESET} {FAINT}… +{left} more line{'s' if left != 1 else ''}{hint}{RESET}"
        )
        if FOLDS:
            full = [
                f"{RAIL}{FAINT}├─{RESET} {MUTED}{_fit(r.rstrip(), rail_room)}{RESET}"
                for r in rows[:EXPANDED_MAX]
            ]
            past = len(rows) - EXPANDED_MAX
            if past > 0:
                full.append(f"{RAIL}{FAINT}├─ … +{past} more lines{RESET}")
            full.append(
                f"{RAIL}{FAINT}├─{RESET} {VERB}ctrl+o{RESET}{MUTED} to hide{RESET}"
            )
            out = [FOLD_START, *out, FOLD_SWAP, *full, FOLD_END]
    mark, colour = ("✓", OK) if ok else ("✗", BAD)
    bits = []
    if note:
        bits.append(note)
    elif exit_code is not None:
        bits.append(f"exit {exit_code}")
    bits.append(fmt_seconds(seconds))
    if rows and count_lines:
        bits.append(f"{len(rows)} line{'s' if len(rows) != 1 else ''}")
    result = _fit(" · ".join(bits), rail_room - 2)
    out.append(f"{RAIL}{FAINT}└─{RESET} {colour}{mark}{RESET} {MUTED}{result}{RESET}")
    return "\n".join(out)
