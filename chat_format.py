"""Structured chat format: one JSON object per turn, beside each .chat file.

The .chat text stays exactly as it is (humans read it, old code loads it).
Next to it, <ts>.turns.jsonl records every turn with an explicit role and kind,
so nothing has to guess from text patterns:

    {"n": 3, "ts": "2026-12-12 03:04 PM", "role": "tool", "kind": "tool_result",
     "text": "...", "chars": 5120, "truncated": false}

role:  user | assistant | tool | system
kind:  user, assistant, tool_result, tool_failed, tool_blocked,
       system_repair, system_resume, tasks, system

Rules the format enforces (2026-12-12, after reading a real thread where 3 of
394 lines were conversation):
  - machine-written "You:" messages (auto-resume) are role=system, not the user;
  - the task-list banner and "Continue from the tool output" nudge appended to
    tool results are stripped from the turn text;
  - long tool output is collapsed (head + tail) with its real length recorded;
  - conversation() returns only what the user and the assistant actually said.

CLI:  python3 chat_format.py backfill [--dir DIR] [--limit N]
      python3 chat_format.py show <chat-file>
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

TOOL_TEXT_LIMIT = 2000
_TAIL = 400

_RESUME_PREFIXES = (
    "Continue automatically from the conversation summary",
    "[Full last session transcript]",
    "[Resumed session from",
)
_KIND_BY_PREFIX: tuple[tuple[str, str], ...] = (
    ("[TOOL FAILED]", "tool_failed"),
    ("[TOOL BLOCKED]", "tool_blocked"),
    ("[HOOK BLOCKED]", "tool_blocked"),
    ("[Directive repair]", "system_repair"),
    ("[Current task list", "tasks"),
    ("[RUN RESULT]", "tool_result"),
    ("[File contents]", "tool_result"),
    ("[Search", "tool_result"),
    ("[CREATE", "tool_result"),
    ("[EDIT", "tool_result"),
    ("[RUNTERM", "tool_result"),
)
_KIND_BY_LABEL = {
    "RUN": "tool_result",
    "READ": "tool_result",
    "CREATE": "tool_result",
    "EDIT": "tool_result",
    "SEARCH": "tool_result",
    "RUNTERM": "tool_result",
    "FAILED": "tool_failed",
    "BLOCKED": "tool_blocked",
    "REPAIR": "system_repair",
    "TASKS": "tasks",
    "RESUME": "system_resume",
    "SYSTEM": "system",
    "BLOCK": "system",
}
_ROLE_BY_KIND = {
    "user": "user",
    "assistant": "assistant",
    "tool_result": "tool",
    "tool_failed": "tool",
    "tool_blocked": "tool",
    "system_repair": "system",
    "system_resume": "system",
    "tasks": "system",
    "system": "system",
}
_NUDGE = "Continue from the tool output"
_TS = r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2} [AP]M"
_HEAD_SPEAKER = re.compile(rf"^\[({_TS})\] (You|AI): ?(.*)$")
_HEAD_LABEL = re.compile(rf"^\[({_TS})\] ── ([A-Z ]+) ──$")


def classify(role: str, content: str) -> str:
    """Kind of one message, from its real role and its content."""
    if role == "assistant":
        return "assistant"
    if role == "system":
        return "system"
    head = content.lstrip()
    if head.startswith(_RESUME_PREFIXES):
        return "system_resume"
    for prefix, kind in _KIND_BY_PREFIX:
        if head.startswith(prefix):
            return kind
    return "user"


def strip_scaffolding(text: str) -> str:
    """Remove the task-list banner + 'Continue from the tool output' nudge that
    the loop appends to the END of tool results. Only cuts a banner that starts a
    line and is followed by the nudge, so typed text mentioning it is untouched."""
    idx = text.rfind("[Current task list")
    if idx < 0 or _NUDGE not in text[idx:]:
        return text
    if idx > 0 and text[idx - 1] != "\n":
        return text
    return text[:idx].rstrip()


def _collapse(text: str) -> tuple[str, bool]:
    if len(text) <= TOOL_TEXT_LIMIT:
        return text, False
    omitted = len(text) - (TOOL_TEXT_LIMIT - _TAIL) - _TAIL
    head = text[: TOOL_TEXT_LIMIT - _TAIL]
    return f"{head}\n…[{omitted} chars omitted]…\n{text[-_TAIL:]}", True


def _make_turn(n: int, ts: str, role: str, content: str, kind_hint: str = "") -> dict:
    kind = classify(role, content)
    if kind == "user" and kind_hint and role != "assistant":
        kind = kind_hint
    text = content
    if kind not in ("user", "assistant"):
        text = strip_scaffolding(text)
    truncated = False
    if _ROLE_BY_KIND[kind] == "tool":
        text, truncated = _collapse(text)
    return {
        "n": n,
        "ts": ts,
        "role": _ROLE_BY_KIND[kind],
        "kind": kind,
        "text": text,
        "chars": len(content),
        "truncated": truncated,
    }


def turns_from_messages(msgs: Iterable[dict], date_str: str) -> list[dict]:
    """Turns for live history messages ({'role', 'content'})."""
    turns: list[dict] = []
    for m in msgs:
        content = m.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        turns.append(_make_turn(len(turns) + 1, date_str, m.get("role", ""), content))
    return turns


def turns_from_chat_text(text: str) -> list[dict]:
    """Rebuild turns from a saved .chat text file (for chats written before this
    format existed). A header-looking line inside a message body would split it;
    the live path (turns_from_messages) has no such limit."""
    entries: list[tuple[str, str, str, list[str]]] = []  # ts, role, hint, lines
    for line in text.splitlines():
        sp = _HEAD_SPEAKER.match(line)
        lb = _HEAD_LABEL.match(line)
        if sp:
            role = "user" if sp.group(2) == "You" else "assistant"
            entries.append((sp.group(1), role, "", [sp.group(3)]))
        elif lb:
            hint = _KIND_BY_LABEL.get(lb.group(2).strip(), "system")
            entries.append((lb.group(1), "user", hint, []))
        elif entries:
            entries[-1][3].append(line)
    turns: list[dict] = []
    for ts, role, hint, lines in entries:
        content = "\n".join(lines).strip("\n")
        turns.append(_make_turn(len(turns) + 1, ts, role, content, hint))
    return turns


def conversation(turns: Iterable[dict]) -> list[dict]:
    """Only what the user and the assistant actually said."""
    return [t for t in turns if t["kind"] in ("user", "assistant")]


def turns_path_for(chat_path: str | Path) -> Path:
    return Path(chat_path).with_suffix(".turns.jsonl")


def write_turns(path: str | Path, turns: Iterable[dict]) -> None:
    """Atomic write, one JSON object per line."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(
            "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in turns),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def read_turns(path: str | Path) -> list[dict]:
    out: list[dict] = []
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
    except (OSError, ValueError):
        return []
    return out


def turns_for_chat(chat_path: str | Path) -> list[dict]:
    """Structured turns for a chat: the saved file if present, otherwise rebuilt
    from the .chat text."""
    saved = read_turns(turns_path_for(chat_path))
    if saved:
        return saved
    try:
        return turns_from_chat_text(Path(chat_path).read_text(errors="replace"))
    except OSError:
        return []


def backfill(chat_dir: str | Path, limit: int | None = None) -> dict[str, int]:
    """Write a .turns.jsonl for every .chat that lacks a current one."""
    made = skipped = 0
    files = sorted(Path(chat_dir).glob("*.chat"), key=lambda p: p.stat().st_mtime)
    for chat in files:
        out = turns_path_for(chat)
        if out.exists() and out.stat().st_mtime >= chat.stat().st_mtime:
            skipped += 1
            continue
        if limit is not None and made >= limit:
            break
        turns = turns_from_chat_text(chat.read_text(errors="replace"))
        if turns:
            write_turns(out, turns)
            made += 1
    return {"written": made, "up_to_date": skipped}


def _main(argv: list[str]) -> Any:
    if len(argv) >= 2 and argv[0] == "show":
        for t in conversation(turns_for_chat(argv[1])):
            print(f"[{t['ts']}] {t['role']}: {t['text'][:400]}")
        return 0
    if argv and argv[0] == "backfill":
        d = Path.home() / ".master_ai_profiles" / "default" / "chats"
        lim: int | None = None
        if "--dir" in argv:
            d = Path(argv[argv.index("--dir") + 1])
        if "--limit" in argv:
            lim = int(argv[argv.index("--limit") + 1])
        print(backfill(d, lim))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
