#!/usr/bin/env python3
"""Write the three Common AI daily briefs from real local sources only.

Three touches a day (~/MD/COMMON_AI_DAILY_BRIEFS.md, Lijah 2026-12-18):
morning (longest, with links), midday (unfinished jobs only) and an
end-of-day roundup (done today, carries over). Sources are local only:
~/MD/PROGRESS.md open boxes, ~/MD/HANDOFF.md recent entries and the git
log of the live repo. No network, no keys, no cron.

Nothing-invented rule: every content line is either a source line (kept
verbatim, word-truncated with an ellipsis at the limit) or a count-derived
template line. Every item carries a file:// link back to its source.
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass

BOX_RE = re.compile(r"^\s*-\s+\[([ x~?])\]\s*(.*)$")
DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
HEAD_RE = re.compile(r"^##\s+(.*)$")

STATE_BY_MARK = {" ": "open", "~": "claimed", "x": "done", "?": "waiting"}

BOX_LIMIT = 140
MORNING_OPEN_CAP = 8
MORNING_NOTE_CAP = 6
MORNING_COMMIT_CAP = 5
LIST_CAP = 10

OPEN_STATES = ("open", "claimed")


class Kinds:
    """The three daily brief kinds (morning / midday / evening)."""

    MORNING = "morning"
    MIDDAY = "midday"
    EVENING = "evening"
    ALL = (MORNING, MIDDAY, EVENING)


@dataclass
class Box:
    state: str  # open | claimed | done | waiting
    text: str
    lane: str
    lineno: int


@dataclass
class Note:
    title: str
    date: str
    lineno: int


@dataclass
class Commit:
    sha: str
    date: str
    subject: str


def trim(text: str, limit: int = BOX_LIMIT) -> str:
    """One plain-words line: collapse whitespace, word-truncate."""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    return flat[:limit].rsplit(" ", 1)[0] + " …"


def _link(label: str, path: pathlib.Path, lineno: int) -> str:
    clean = label.replace("[", "(").replace("]", ")")
    return f"[{clean}]({path.resolve().as_uri()}#L{lineno})"


def parse_progress(path: pathlib.Path) -> list[Box]:
    """Checklist boxes: state, text, enclosing ## section, line number."""
    boxes: list[Box] = []
    section = ""
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        head = HEAD_RE.match(line)
        if head:
            section = head.group(1).strip()
            continue
        box = BOX_RE.match(line)
        if not box:
            continue
        text = box.group(2).strip()
        if not text:
            continue
        boxes.append(
            Box(
                state=STATE_BY_MARK[box.group(1)],
                text=text,
                lane=section,
                lineno=lineno,
            )
        )
    return boxes


def parse_handoff(path: pathlib.Path) -> list[Note]:
    """Dated ## entries: title, date, line number."""
    notes: list[Note] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        head = HEAD_RE.match(line)
        if not head:
            continue
        title = head.group(1).strip()
        dated = DATE_RE.search(title)
        if not dated:
            continue
        notes.append(Note(title=title, date=dated.group(1), lineno=lineno))
    return notes


def git_log(repo: pathlib.Path, since: str) -> list[Commit]:
    """Commits with an author date on or after ``since`` (YYYY-MM-DD)."""
    out = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "log",
            "--date=short",
            "--pretty=%H%x09%ad%x09%s",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    commits: list[Commit] = []
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        sha, day, subject = parts
        if day >= since:
            commits.append(Commit(sha=sha[:7], date=day, subject=subject.strip()))
    return commits


def _bullet(text: str, source: pathlib.Path, lineno: int) -> str:
    return f"- {trim(text)} — {_link('source', source, lineno)}"


def _open_list(boxes: list[Box], progress: pathlib.Path, cap: int) -> list[str]:
    bullets = [
        _bullet(b.text, progress, b.lineno) for b in boxes if b.state in OPEN_STATES
    ]
    return bullets[:cap]


def _waiting_list(boxes: list[Box], progress: pathlib.Path) -> list[str]:
    return [_bullet(b.text, progress, b.lineno) for b in boxes if b.state == "waiting"]


def _done_today(boxes: list[Box], progress: pathlib.Path, date: str) -> list[str]:
    bullets = []
    for b in boxes:
        if b.state != "done":
            continue
        dated = DATE_RE.search(b.text)
        if dated and dated.group(1) == date:
            bullets.append(_bullet(b.text, progress, b.lineno))
    return bullets[:LIST_CAP]


def _commits_on(
    commits: list[Commit], repo: pathlib.Path, date: str, cap: int
) -> list[str]:
    bullets = [
        f"- {trim(c.subject)} ({c.sha}) — [code]({repo.resolve().as_uri()})"
        for c in commits
        if c.date == date
    ]
    return bullets[:cap]


def _notes_recent(
    notes: list[Note], handoff: pathlib.Path, date: str, days: int
) -> list[str]:
    oldest = (dt.date.fromisoformat(date) - dt.timedelta(days=days)).isoformat()
    fresh = [n for n in notes if n.date >= oldest]
    return [_bullet(n.title, handoff, n.lineno) for n in fresh[-MORNING_NOTE_CAP:]]


def build_morning(
    date: str,
    boxes: list[Box],
    notes: list[Note],
    commits: list[Commit],
    progress: pathlib.Path,
    handoff: pathlib.Path,
    repo: pathlib.Path,
) -> str:
    # Lijah's rule (2026-12-20): the count is ONLY real unchecked boxes —
    # it must equal grep -c '^- \[ \]' ~/MD/PROGRESS.md, read fresh each
    # run. Claimed ([~]) boxes are listed below but not counted.
    open_count = sum(1 for b in boxes if b.state == "open")
    lines = [f"# Morning brief — {date}", ""]
    lines.append(f"{open_count} unchecked boxes in the project right now.")
    lines += ["", "## Still open", ""]
    open_bullets = _open_list(boxes, progress, MORNING_OPEN_CAP)
    lines += open_bullets or ["- Nothing open right now."]
    lines += ["", "## Recent notes", ""]
    note_bullets = _notes_recent(notes, handoff, date, days=2)
    lines += note_bullets or ["- Nothing new in the handoff doc."]
    lines += ["", "## Landed on git today", ""]
    commit_bullets = _commits_on(commits, repo, date, MORNING_COMMIT_CAP)
    lines += commit_bullets or ["- Nothing landed on git today."]
    return "\n".join(lines) + "\n"


def build_midday(date: str, boxes: list[Box], progress: pathlib.Path) -> str:
    lines = [f"# Midday — unfinished, {date}", "", "## Still open", ""]
    open_bullets = _open_list(boxes, progress, LIST_CAP)
    lines += open_bullets or ["- Nothing open right now."]
    lines += ["", "## Waiting on Lijah", ""]
    waiting = _waiting_list(boxes, progress)
    lines += waiting or ["- Nothing is waiting on Lijah."]
    return "\n".join(lines) + "\n"


def build_evening(
    date: str,
    boxes: list[Box],
    commits: list[Commit],
    progress: pathlib.Path,
    repo: pathlib.Path,
) -> str:
    lines = [f"# End-of-day roundup — {date}", "", "## Done today", ""]
    done = _done_today(boxes, progress, date)
    done += _commits_on(commits, repo, date, MORNING_COMMIT_CAP)
    lines += done or ["- Nothing recorded done today yet."]
    lines += ["", "## Carries over", ""]
    open_bullets = _open_list(boxes, progress, LIST_CAP)
    lines += open_bullets or ["- Nothing open to carry over."]
    return "\n".join(lines) + "\n"


def write_brief(
    kind: str,
    date: str,
    outdir: pathlib.Path,
    progress_path: pathlib.Path | None = None,
    handoff_path: pathlib.Path | None = None,
    repo: pathlib.Path | None = None,
) -> pathlib.Path:
    """Build one brief kind and write it to ``{outdir}/{date}-{kind}.md``."""
    if kind not in Kinds.ALL:
        raise ValueError(f"unknown brief kind: {kind}")
    progress_path = (progress_path or pathlib.Path("~/MD/PROGRESS.md")).expanduser()
    handoff_path = (handoff_path or pathlib.Path("~/MD/HANDOFF.md")).expanduser()
    repo = (repo or pathlib.Path("~/projects/master-ai-live")).expanduser()
    boxes = parse_progress(progress_path)
    commits = git_log(repo, since=date)
    if kind == "morning":
        notes = parse_handoff(handoff_path)
        text = build_morning(
            date, boxes, notes, commits, progress_path, handoff_path, repo
        )
    elif kind == "midday":
        text = build_midday(date, boxes, progress_path)
    else:
        text = build_evening(date, boxes, commits, progress_path, repo)
    outdir = outdir.expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{date}-{kind}.md"
    out.write_text(text, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write the Common AI daily briefs (local sources only)."
    )
    parser.add_argument("kind", choices=Kinds.ALL)
    parser.add_argument("--date", default=dt.date.today().isoformat())
    parser.add_argument("--outdir", default="~/.common_ai/briefs", type=pathlib.Path)
    parser.add_argument("--progress", default="~/MD/PROGRESS.md", type=pathlib.Path)
    parser.add_argument("--handoff", default="~/MD/HANDOFF.md", type=pathlib.Path)
    parser.add_argument(
        "--repo", default="~/projects/master-ai-live", type=pathlib.Path
    )
    args = parser.parse_args(argv)
    out = write_brief(
        args.kind,
        args.date,
        args.outdir,
        progress_path=args.progress,
        handoff_path=args.handoff,
        repo=args.repo,
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
