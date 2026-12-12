"""The live to-do list in the Sensei thread, in the one-column layout.

2026-12-12: Lijah asked for the checklist every other harness shows (Claude
Code's todo list, Hermes' todoPanel, OpenCode, Qwen Code). Sensei already
kept a task list on disk (TASK_ADD / TASK_DONE, `task list`), but the thread
only ever showed one line: "[tasks: 3/5 done, 2 pending]". Now each change
draws the whole list: done items ticked and dimmed, the one being worked on
highlighted, the rest waiting.

    ●   TASKS     2/4 done
      ├─ ✔ find where Ollama keeps its models
      ├─ ✔ measure ~/.hermes
      ├─ ▶ explain what is using the space
      └─ ○ offer what can safely go
"""

from __future__ import annotations

import glyphs

RESET = "\x1b[0m"
DIM = "\x1b[38;5;245m"
DONE = "\x1b[9;38;5;242m"  # struck through, grey
NOW = "\x1b[1;38;5;214m"  # bold amber: the one being worked on
TODO = "\x1b[38;5;252m"
TOOL = "\x1b[38;5;173m"
TICK = "\x1b[38;5;114m"
MAX_ITEMS = 12


def fresh_list(tasks: list[dict]) -> bool:
    """A new request starts a new list once every old item is done, so a
    finished checklist doesn't hang around forever (and get re-fed to the
    model as 'All tasks done.' on every turn)."""
    return bool(tasks) and all(t.get("done") for t in tasks)


def render(tasks: list[dict], width: int | None = None, numbered: bool = False) -> str:
    if not tasks:
        return ""
    w = width or glyphs.screen_width()
    done = sum(1 for t in tasks if t.get("done"))
    head = glyphs.tag(
        "●",
        f"{TOOL}{glyphs.label('TASKS')}{RESET}{DIM}{done}/{len(tasks)} done{RESET}",
        colour=TOOL,
        width=w,
    )
    rail = glyphs.step_indent()
    room = w - len(rail) - 6
    now = next((i for i, t in enumerate(tasks) if not t.get("done")), None)
    shown = tasks[:MAX_ITEMS]
    lines = [head]
    for i, t in enumerate(shown):
        text = (t.get("text") or "").strip().replace("\n", " ")
        if numbered:  # `task done N` needs the numbers
            text = f"{i + 1}. {text}"
        if glyphs.cols(text) > room:
            text = text[: max(room - 1, 1)] + "…"
        last = i == len(shown) - 1 and len(tasks) <= MAX_ITEMS
        branch = "└─" if last else "├─"
        if t.get("done"):
            item = f"{TICK}✔{RESET} {DONE}{text}{RESET}"
        elif i == now:
            item = f"{NOW}▶ {text}{RESET}"
        else:
            item = f"{TODO}○ {text}{RESET}"
        lines.append(f"{rail}{DIM}{branch}{RESET} {item}")
    if len(tasks) > MAX_ITEMS:
        lines.append(f"{rail}{DIM}└─ … {len(tasks) - MAX_ITEMS} more{RESET}")
    return "\n".join(lines)
