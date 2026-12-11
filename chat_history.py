"""Find Sensei's saved conversations by what the user actually said.

All chats live in ONE folder, ~/.master_ai_profiles/<profile>/chats
(~/.master_ai_chats is a pointer to it since 2026-12-11). Two real failures
shaped this module:
  - a search of only the old folder missed months of history;
  - the search used guessed topic words ("qwen2.5:3b") instead of the user's
    ("grade"), and the saved chat said "rate". Words in the same synonym group
    now count as the same word.

CLI:  python3 chat_history.py grade harness            # list matching chats
      python3 chat_history.py grade harness --show     # print the newest match's Q and A
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

LEGACY_DIR = Path.home() / ".master_ai_chats"
_DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} [^\]]+)\]")
_NOISE = ("[Current task list", "All tasks done")
# Lines that are about SEARCHING history, not the thing being searched for.
_META = (
    "previous chat",
    "past chat",
    "earlier chat",
    "remember me",
    "check the previous",
    "look back",
)

SYNONYM_GROUPS = [
    {
        "grade",
        "graded",
        "grading",
        "rate",
        "rated",
        "rating",
        "score",
        "scored",
        "rank",
        "ranking",
        "compare",
        "compared",
        "comparison",
        "benchmark",
        "evaluate",
    },
    {"harness", "harnesses", "framework", "agent", "sensei", "stack"},
    {"conversation", "chat", "thread", "session", "talk"},
]


def _variants(word: str) -> list[str]:
    w = word.lower().strip()
    for group in SYNONYM_GROUPS:
        if w in group:
            return sorted(group)
    return [w]


def _groups(words: Iterable[str]) -> list[list[str]]:
    return [_variants(w) for w in words if w.strip()]


def _has_all(text: str, groups: list[list[str]]) -> bool:
    low = text.lower()
    return all(any(v in low for v in g) for g in groups)


def _recency(path: Path) -> tuple[float, str]:
    """Newest activity first. Chat ids are epoch seconds, but names like
    pupil_* are not, so file time decides; the name only breaks ties."""
    try:
        return (path.stat().st_mtime, path.name)
    except OSError:
        return (0.0, path.name)


def chat_dirs(current: Path | None = None, legacy: Path | None = None) -> list[Path]:
    """Existing chat folders, current first, no duplicates (a pointer to the same
    folder counts once)."""
    out: list[Path] = []
    for d in (current, legacy if legacy is not None else LEGACY_DIR):
        if d and d.is_dir() and d.resolve() not in [x.resolve() for x in out]:
            out.append(d)
    return out


def all_files(
    pattern: str = "*.chat", current: Path | None = None, legacy: Path | None = None
) -> list[Path]:
    """Files matching *pattern* across every folder, newest name first; if the
    same file name is in both, the current folder's copy wins."""
    seen: dict[str, Path] = {}
    for d in chat_dirs(current, legacy):
        for p in d.glob(pattern):
            seen.setdefault(p.name, p)
    return sorted(seen.values(), key=_recency, reverse=True)


def search(
    words: Iterable[str],
    current: Path | None = None,
    legacy: Path | None = None,
    limit: int = 20,
    skip: Iterable[str] = (),
) -> list[dict]:
    """Chats where every word (or one of its synonyms) appears, newest first.
    Each hit has the chat's date, the first of the user's lines that matched,
    and its path."""
    groups = _groups(words)
    if not groups:
        return []
    skipped = {str(x) for x in skip}
    hits: list[dict] = []
    for path in all_files("*.chat", current, legacy):
        if path.name.startswith("pupil_") or path.stem in skipped:
            continue  # automated API test chats / the session being asked from
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if not _has_all(text, groups):
            continue
        date = snippet = ""
        for line in text.splitlines():
            m = _DATE.match(line)
            if m:
                date = m.group(1)
            if "] You:" in line and not snippet and _has_all(line, groups):
                said = line.split("] You:", 1)[1].strip()
                if not any(m in said.lower() for m in _META):
                    snippet = said
                    break
        hits.append({"path": str(path), "date": date, "snippet": snippet[:200]})
    # A chat where the user's OWN message matched is the real answer; chats that
    # only mention the words somewhere come after, each group newest first.
    hits.sort(key=lambda h: not h["snippet"])
    return hits[:limit]


def exchange(path: str | Path, words: Iterable[str], max_chars: int = 2500) -> str:
    """The first user message that matches plus the AI answer after it, so the
    model reads what was actually said instead of searching again."""
    groups = _groups(words)
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return ""
    for i, line in enumerate(lines):
        if (
            "] You:" in line
            and _has_all(line, groups)
            and not any(m in line.lower() for m in _META)
        ):
            block = [line]
            for nxt in lines[i + 1 :]:
                if "] You:" in nxt:
                    break
                if nxt.strip() and not nxt.startswith(_NOISE):
                    block.append(nxt)
            return "\n".join(block)[:max_chars]
    return ""


def where_text(current: Path | None = None, session: str | int | None = None) -> str:
    """Paragraph for the model: where history lives and how to search it."""
    dirs = ", ".join(str(d) for d in chat_dirs(current))
    me = Path(__file__).resolve()
    return (
        f"SAVED CHATS live in: {dirs}. When the user refers to something said "
        f"before, run: python3 {me} <the user's own words> --show"
        + (f" --skip {session}" if session else "")
        + " "
        "(grade/rate/score/compare and harness/framework/agent count as the same "
        "word; newest chat first; --show prints the top matching questions and "
        "their answers). Search with the USER'S words, never guessed topic terms, and "
        "read the newest hit before anything else."
    )


if __name__ == "__main__":
    argv = sys.argv[1:]
    skip: list[str] = []
    if "--skip" in argv:
        i = argv.index("--skip")
        skip = argv[i + 1 : i + 2]
        del argv[i : i + 2]
    args = [a for a in argv if a != "--show"]
    if not args:
        raise SystemExit("usage: chat_history.py <word> [<word> ...] [--show]")
    prof = os.environ.get("MASTER_AI_PROFILE", "default")
    found = search(
        args, current=Path.home() / ".master_ai_profiles" / prof / "chats", skip=skip
    )
    for h in found:
        print(f"{h['date']:20}  {h['path']}\n    {h['snippet']}")
    print(f"{len(found)} matching chat(s)")
    if "--show" in sys.argv[1:]:
        for h in [h for h in found if h["snippet"]][:3]:
            print(f"\n--- {h['date']}  {Path(h['path']).name} ---")
            print(exchange(h["path"], args))
