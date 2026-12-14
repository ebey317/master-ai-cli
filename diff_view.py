"""Edit diffs in the Sensei thread, in the one-column layout.

2026-12-12: Lijah asked for the edit view every other harness has (Claude
Code, Hermes, OpenCode, Qwen Code). The old EDIT card printed the whole
find-block as removed and the whole replace-block as added, so a one-word
change looked like a rewrite. This shows a real line diff instead: only the
lines that changed are red/green, with a little unchanged context around
them and real file line numbers.

    ●   EDIT      master_ai.py  +2 −1
      ├─  41   def greet(name):
      ├─  42 − return "hi"
      ├─  42 + return f"hi {name}"
      ├─  43 + # friendlier
      └─ +2 −1 · line 41
"""

from __future__ import annotations

import difflib

import glyphs

RESET = "\x1b[0m"
DIM = "\x1b[38;5;245m"
TOOL = "\x1b[38;5;173m"
ADD = "\x1b[38;5;16;48;5;151m"  # dark text on soft green
DEL = "\x1b[38;5;16;48;5;217m"  # dark text on soft red
ADD_FG = "\x1b[38;5;114m"
DEL_FG = "\x1b[38;5;210m"
CONTEXT = 1  # unchanged lines kept around each change
MAX_ROWS = 30  # longer diffs are clipped with "… N more lines"


def counts(old: str, new: str) -> tuple[int, int]:
    """(lines added, lines removed) between two texts."""
    added = removed = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
        None, old.splitlines(), new.splitlines(), autojunk=False
    ).get_opcodes():
        if op in ("replace", "delete"):
            removed += i2 - i1
        if op in ("replace", "insert"):
            added += j2 - j1
    return added, removed


def rows(old: str, new: str, start_line: int = 1) -> list[tuple[str, int, str]]:
    """Diff rows as (kind, line_number, text); kind is ' ', '-', '+' or '…'.
    Removed lines carry their old line number, added lines their new one."""
    a, b = old.splitlines(), new.splitlines()
    out: list[tuple[str, int, str]] = []
    for group in difflib.SequenceMatcher(
        None, a, b, autojunk=False
    ).get_grouped_opcodes(CONTEXT):
        if out:
            out.append(("…", 0, ""))
        for op, i1, i2, j1, j2 in group:
            if op == "equal":
                out += [(" ", start_line + i, a[i]) for i in range(i1, i2)]
                continue
            out += [("-", start_line + i, a[i]) for i in range(i1, i2)]
            out += [("+", start_line + j, b[j]) for j in range(j1, j2)]
    return out


def _clip(text: str, room: int) -> str:
    text = text.replace("\t", "    ")
    return text if glyphs.cols(text) <= room else text[: max(room - 1, 1)] + "…"


def render(
    path: str, old: str, new: str, start_line: int = 1, width: int | None = None
) -> str:
    """The whole diff block, every line within the panel width."""
    import os

    w = width or glyphs.screen_width()
    added, removed = counts(old, new)
    tally = f"{ADD_FG}+{added}{RESET} {DEL_FG}−{removed}{RESET}"
    head = glyphs.tag(
        "●",
        f"{TOOL}{glyphs.label('EDIT')}{RESET}{os.path.basename(path)}  {tally}",
        colour=TOOL,
        width=w,
    )
    body = rows(old, new, start_line)
    rail = glyphs.step_indent()
    numw = max((len(str(n)) for _k, n, _t in body), default=1)
    room = w - len(rail) - 3 - numw - 3 - 1
    lines = [head]
    for kind, num, text in body[:MAX_ROWS]:
        if kind == "…":
            lines.append(f"{rail}{DIM}├─ {' ' * numw}  ⋮{RESET}")
            continue
        shown = _clip(text, room)
        pad = " " * max(room - glyphs.cols(shown), 0)
        if kind == "-":
            mark = f"{DEL} − {shown}{pad}{RESET}"
        elif kind == "+":
            mark = f"{ADD} + {shown}{pad}{RESET}"
        else:
            mark = f"{DIM}   {shown}{RESET}"
        lines.append(f"{rail}{DIM}├─ {num:>{numw}}{RESET}{mark}")
    more = len(body) - MAX_ROWS
    first = next((n for k, n, _t in body if k in "-+"), start_line)
    foot = f"+{added} −{removed} · line {first}"
    if more > 0:
        foot += f" · … {more} more lines"
    lines.append(f"{rail}{DIM}└─ {foot}{RESET}")
    return "\n".join(lines)
