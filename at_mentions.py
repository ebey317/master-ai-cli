"""@file mentions: attach a file (or folder listing) by naming it in a message.

2026-12-12: Lijah asked for the @file every other harness has (Claude Code,
Hermes, OpenCode, Qwen Code). Typing "@" in the Sensei input pops up file
and folder names to pick from; on send, every @path that exists is attached
through the same path as `attach <file>` (same read fence, same document
reader), so "explain @master_ai.py's routing" just works.

Email addresses and @handles that aren't files are left alone.
"""

from __future__ import annotations

import os
import re

# "@" at a word start (not inside an email), then a path-ish run of characters.
MENTION_RE = re.compile(r"(?<![\w@])@((?:~|\.{1,2})?/?[\w.\-/~+]+)")
_TRAIL = ".,;:!?)'\""


def _resolve(raw: str, cwd: str) -> str:
    p = os.path.expanduser(raw)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))


def find(text: str, cwd: str | None = None) -> list[str]:
    """Existing files/folders mentioned with @, in order, without repeats.
    Sentence punctuation stuck to the end ("@notes.txt.") is ignored."""
    cwd = cwd or os.getcwd()
    out: list[str] = []
    for m in MENTION_RE.finditer(text or ""):
        raw = m.group(1)
        for cand in (raw, raw.rstrip(_TRAIL)):
            path = _resolve(cand, cwd)
            if cand and os.path.exists(path):
                if path not in out:
                    out.append(path)
                break
    return out


def complete(prefix: str, cwd: str | None = None, limit: int = 40) -> list[str]:
    """Candidates for what follows '@': folders first (with a trailing '/'),
    then files. Hidden entries only when the typed name starts with '.'."""
    cwd = cwd or os.getcwd()
    head, base = os.path.split(prefix)
    folder = _resolve(head, cwd) if head else cwd
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    picks = []
    for name in names:
        if not name.startswith(base):
            continue
        if name.startswith(".") and not base.startswith("."):
            continue
        is_dir = os.path.isdir(os.path.join(folder, name))
        shown = os.path.join(head, name) + ("/" if is_dir else "")
        picks.append((not is_dir, name.lower(), shown))
    return [s for _d, _n, s in sorted(picks)[:limit]]


def folder_listing(path: str, limit: int = 200) -> str:
    """What gets attached for an @folder: its entries, folders marked '/'."""
    try:
        names = sorted(os.listdir(path))
    except OSError as e:
        return f"[could not list {path}: {e}]"
    rows = [n + ("/" if os.path.isdir(os.path.join(path, n)) else "") for n in names]
    more = len(rows) - limit
    return "\n".join(rows[:limit]) + (f"\n… {more} more" if more > 0 else "")
