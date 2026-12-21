"""Tests for brief_writer.py: three daily briefs from real local sources only.

Fixed fake inputs and a fixed date (2026-12-20) so the tests never depend on
the day they run. The core rule under test: every content line in a brief
traces back to a source line (PROGRESS box, HANDOFF heading, git subject) or
is one of a few count-derived template lines -- nothing is invented.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess

import pytest

from brief_writer import (
    Kinds,
    parse_handoff,
    parse_progress,
    write_brief,
)

FIXED_DATE = "2026-12-20"

PROGRESS_TEXT = """\
# PROGRESS BOARD

## LANE: Hermes (CLI)
- [x] 5. old done box yesterday: polished the widget 2026-12-19
- [ ] 6. add the tea timer to the kitchen panel
- [~] 7. Claude 2026-12-20 09:00 (claimed) — fix the squeaky door script
- [x] 8. done today: watered the plants 2026-12-20
- [?] 9. needs Lijah: choose the paint colour

## LANE: hy4 (voice)
- [ ] 10. wire the doorbell to the bridge
"""

HANDOFF_TEXT = """\
# HANDOFF

## 2026-11-01 Hermes - ancient note nobody needs
old body

## 2026-12-19 Hermes - parity MIMO results
Flash 7/10.

## 2026-12-20 hy4 - voice events READY
Proof inside.
"""

COMMIT_SUBJECTS = [
    ("aaaa111", "2026-12-18", "old commit that must not appear"),
    ("bbbb222", "2026-12-19", "yesterday commit also must not appear"),
    ("cccc333", "2026-12-20", "fix the squeaky door for real"),
    ("dddd444", "2026-12-20", "add tea timer switch"),
]

TEMPLATE_LINES = {
    "Morning brief",
    "unchecked boxes in the project right now",
    "Recent notes",
    "Landed on git today",
    "Midday",
    "unfinished",
    "Still open",
    "Waiting on Lijah",
    "Nothing is waiting on Lijah.",
    "End-of-day roundup",
    "Done today",
    "Nothing recorded done today yet.",
    "Carries over",
    "Nothing open to carry over.",
    "PROGRESS",
    "HANDOFF",
    "code",
}


def write_sources(tmp_path: pathlib.Path) -> dict[str, pathlib.Path]:
    progress = tmp_path / "PROGRESS.md"
    progress.write_text(PROGRESS_TEXT, encoding="utf-8")
    handoff = tmp_path / "HANDOFF.md"
    handoff.write_text(HANDOFF_TEXT, encoding="utf-8")
    return {"progress": progress, "handoff": handoff}


def make_git_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@example.test",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.test",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "file.txt").write_text("one\n", encoding="utf-8")
    for i, (_sha, day, subject) in enumerate(COMMIT_SUBJECTS):
        env["GIT_AUTHOR_DATE"] = f"{day}T08:0{i}:00"
        env["GIT_COMMITTER_DATE"] = f"{day}T08:0{i}:00"
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", subject],
            cwd=repo,
            check=True,
            env=env,
        )
        (repo / "file.txt").write_text(f"work {i + 2}\n", encoding="utf-8")
    return repo


def run_writer(
    kind: str,
    tmp_path: pathlib.Path,
    sources: dict[str, pathlib.Path],
    repo: pathlib.Path,
) -> pathlib.Path:
    outdir = tmp_path / "briefs"
    path = write_brief(
        kind,
        FIXED_DATE,
        outdir,
        progress_path=sources["progress"],
        handoff_path=sources["handoff"],
        repo=repo,
    )
    return path


def content_fragments(path: pathlib.Path) -> list[str]:
    """Human text fragments from bullet lines, stripped of link brackets.

    A trailing "(sha)" is git data and an ellipsis marks a word-truncation
    of a source line; both are stripped so the corpus check tests prose.
    """
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("- "):
            continue
        body = line[2:]
        cut = body.find(" — [")
        fragment = body[:cut] if cut >= 0 else body
        fragment = re.sub(r"\s+\([0-9a-f]{7}\)$", "", fragment)
        fragment = fragment.replace(" …", "")
        out.append(fragment)
    return out


def test_parsers_read_fixed_fake_inputs(tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    boxes = parse_progress(sources["progress"])
    states = {(b.state, b.text) for b in boxes}
    assert ("open", "6. add the tea timer to the kitchen panel") in states
    assert (
        "claimed",
        "7. Claude 2026-12-20 09:00 (claimed) — fix the squeaky door script",
    ) in states
    assert ("done", "8. done today: watered the plants 2026-12-20") in states
    assert ("waiting", "9. needs Lijah: choose the paint colour") in states
    lanes = {b.lane for b in boxes if b.lane}
    assert any("hy4" in lane for lane in lanes)
    notes = parse_handoff(sources["handoff"])
    titles = [n.title for n in notes]
    assert "2026-12-19 Hermes - parity MIMO results" in titles
    assert "2026-12-20 hy4 - voice events READY" in titles


@pytest.mark.parametrize("kind", Kinds.ALL)
def test_three_kinds_write_named_files(kind: str, tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    path = run_writer(kind, tmp_path, sources, repo)
    assert path.name == f"{FIXED_DATE}-{kind}.md"
    assert path.exists()


def test_morning_counts_only_unchecked_boxes_and_lists_the_rest(
    tmp_path: pathlib.Path,
) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    text = run_writer("morning", tmp_path, sources, repo).read_text(encoding="utf-8")
    # Only real '- [ ]' boxes count (equals grep -c '^- \[ \]'); the
    # claimed '[~]' box stays listed but is never counted.
    assert "2 unchecked boxes in the project right now." in text
    assert "add the tea timer to the kitchen panel" in text
    assert "fix the squeaky door script" in text
    assert "2026-12-19 Hermes - parity MIMO results" in text
    assert "fix the squeaky door for real" in text
    # Links instead of explanations.
    assert "file://" in text
    # Done boxes are not open items.
    assert "watered the plants" not in text
    assert "old done box yesterday" not in text
    # Only recent git work.
    assert "old commit that must not appear" not in text
    assert "yesterday commit also must not appear" not in text


def test_midday_is_unfinished_only(tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    text = run_writer("midday", tmp_path, sources, repo).read_text(encoding="utf-8")
    assert "fix the squeaky door script" in text
    assert "add the tea timer to the kitchen panel" in text
    assert "wire the doorbell to the bridge" in text
    assert "needs Lijah: choose the paint colour" in text
    # No done boxes, no notes, no commits in the midday brief.
    assert "watered the plants" not in text
    assert "parity MIMO" not in text
    assert "tea timer switch" not in text


def test_evening_is_done_plus_carryover(tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    text = run_writer("evening", tmp_path, sources, repo).read_text(encoding="utf-8")
    assert "watered the plants" in text
    assert "fix the squeaky door for real" in text
    assert "add tea timer switch" in text
    # Yesterday's done box is not today's work.
    assert "old done box yesterday" not in text
    assert "yesterday commit also must not appear" not in text
    # Whatever is still open carries over.
    assert "add the tea timer to the kitchen panel" in text
    assert "wire the doorbell to the bridge" in text


def test_nothing_is_invented(tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    corpus_lines = [
        *sources["progress"].read_text(encoding="utf-8").splitlines(),
        *sources["handoff"].read_text(encoding="utf-8").splitlines(),
    ]
    subjects = [s for _, _day, s in COMMIT_SUBJECTS]
    for kind in Kinds.ALL:
        path = run_writer(kind, tmp_path, sources, repo)
        for fragment in content_fragments(path):
            if any(fragment.startswith(t) for t in TEMPLATE_LINES):
                continue
            if fragment in ("Nothing open right now.",):
                continue
            in_sources = any(fragment in line for line in corpus_lines)
            in_commits = any(fragment in s for s in subjects)
            assert in_sources or in_commits, f"{kind}: invented fragment: {fragment!r}"
        body = path.read_text(encoding="utf-8")
        assert "brontosaur" not in body


def test_counts_match_real_boxes(tmp_path: pathlib.Path) -> None:
    sources = write_sources(tmp_path)
    repo = make_git_repo(tmp_path)
    # The morning count must equal exactly what
    # grep -c '^- \[ \]' would say about the same file.
    grep_count = sum(
        1
        for line in sources["progress"].read_text(encoding="utf-8").splitlines()
        if line.startswith("- [ ]")
    )
    morning = run_writer("morning", tmp_path, sources, repo).read_text(encoding="utf-8")
    assert f"{grep_count} unchecked boxes" in morning
