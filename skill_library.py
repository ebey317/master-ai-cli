"""The skills you already have, in one list (2026-12-20).

Sensei finds skills in three folders (sensei_tables._MARKDOWN_SKILL_DIRS): the
universal ~/.agents/skills, Claude Code's ~/.claude/skills, and Sensei's own
~/.master_ai_skills. Before this, bare `skill` only browsed the marketplace and
failed when two sources were registered; nothing listed what is installed.

Read-only: it opens SKILL.md files and never writes, runs or installs anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DESC_MAX = 72


@dataclass(frozen=True)
class SkillInfo:
    name: str
    description: str
    folder: str  # the folder it was found in, as shown to the person (~/...)
    runs: bool  # has a recipe.py, so `skill run <name>` works


def _dirs() -> tuple:
    from sensei_tables import _MARKDOWN_SKILL_DIRS

    return tuple(_MARKDOWN_SKILL_DIRS)


def _short(path: Path) -> str:
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home) :] if text.startswith(home) else text


def description_of(text: str) -> str:
    """The one-line description from a SKILL.md frontmatter block, or "". Handles
    a plain value, a quoted value, and the folded/literal block styles (> >- | |-)
    where the text sits on the indented lines below."""
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    block = text[3:end] if end != -1 else text[3:]
    lines = block.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^description:\s*(.*)$", line)
        if not m:
            continue
        value = m.group(1).strip()
        if value[:1] in (">", "|"):
            parts = []
            for nxt in lines[i + 1 :]:
                if nxt.strip() and not nxt.startswith((" ", "\t")):
                    break
                if nxt.strip():
                    parts.append(nxt.strip())
            value = " ".join(parts)
        return " ".join(value.strip().strip("\"'").split())
    return ""


def installed_skills() -> list:
    """Every skill with a SKILL.md, once each by name. A name found in more than
    one folder is listed from the first folder searched (the same order
    _find_markdown_skill uses), so the list matches what Sensei would load."""
    found: dict[str, SkillInfo] = {}
    for base in _dirs():
        try:
            entries = sorted(Path(base).iterdir())
        except OSError:
            continue
        for d in entries:
            f = d / "SKILL.md"
            try:
                if d.name in found or not f.is_file():
                    continue
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            found[d.name] = SkillInfo(
                d.name,
                description_of(text),
                _short(Path(base)),
                (d / "recipe.py").is_file(),
            )
    return sorted(found.values(), key=lambda s: (s.folder, s.name))


def format_library(skills: Any = None) -> str:
    """The list as plain lines, numbered, grouped by folder. The number is
    position in this same list (1-based) — skill_by_index() uses the
    identical order, so "skill run 3" matches what's printed here."""
    skills = installed_skills() if skills is None else list(skills)
    if not skills:
        return "no skills installed yet. `skill learn` makes one from this chat."
    out = [f"your skills ({len(skills)})"]
    width = min(max(len(s.name) for s in skills), 28)
    num_width = len(str(len(skills)))
    folder = None
    for i, s in enumerate(skills, start=1):
        if s.folder != folder:
            folder = s.folder
            out.append(f"\n{folder}")
        desc = (
            s.description
            if len(s.description) <= DESC_MAX
            else s.description[: DESC_MAX - 1].rstrip() + "…"
        )
        mark = "  [runs]" if s.runs else ""
        out.append(
            f"  {i:>{num_width}}. {s.name:<{width}}  {desc or '(no description)'}{mark}"
        )
    out.append(
        "\nskill browse <source> finds more · skill learn makes one from this chat · skill run <name-or-number> runs one marked [runs]"
    )
    return "\n".join(out)


def skill_by_index(n: int, skills: Any = None) -> SkillInfo | None:
    """The skill at position n (1-based) in the exact order format_library()
    numbers them, or None if n is out of range. Lets a bare number from
    `skill list` be used as `skill run <n>` without re-deriving the sort."""
    skills = installed_skills() if skills is None else list(skills)
    if n < 1 or n > len(skills):
        return None
    return skills[n - 1]
