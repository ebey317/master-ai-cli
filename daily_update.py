"""What changed, by layer: code, notes and conversations in one plain digest.

2026-12-19 (Lijah): "am I getting the harness, code, thread, everything, all
the work I've been doing on Master AI?" and "the notes help us build code,
they're kind of like prompts". So the digest reads the real evidence instead
of one agent's memory of the day:

  code    git commits in each Master AI repo, sorted by layer
  context notes, skills, plans and soul/user files the agents read as prompts
  threads conversations saved in ~/.master_ai_chats

No network and no model call. Pure functions plus a few small file helpers.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

# icon, short name, what the layer is in plain words. Icons are plain wide
# emoji (no U+FE0F selector) so every terminal lines them up.
LAYERS: OrderedDict[str, tuple[str, str, str]] = OrderedDict(
    [
        (
            "harness",
            ("🔧", "Harness", "how Sensei reads replies, runs tools and recovers"),
        ),
        ("interface", ("🪟", "Interface", "the menus, cards and buttons you see")),
        ("services", ("🔊", "Services", "voice, servers and background programs")),
        (
            "context",
            (
                "📚",
                "Context",
                "prompts, memory notes, skills and plans the agents read",
            ),
        ),
        ("tests", ("🧪", "Tests", "checks that keep it all working")),
        ("threads", ("💬", "Threads", "conversations you and the agents had")),
    ]
)

_INTERFACE_NAMES = {
    "sensei_tui.py",
    "glyphs.py",
    "tool_trail.py",
    "settings_menu.py",
    "command_registry.py",
    "shell_colors.py",
    "thread_style.py",
    "pupil.html",
}
_SERVICE_RE = re.compile(
    r"(^|/)(stt_server|subagent_voice|ptt_[a-z_]+|ctrl_state|f13_[a-z_]+|tts[a-z_]*)\.py$|\.service$"
)

SETTING_KEY = "UPDATES_DAILY"
MAX_PER_LAYER = 6


def layer_of(path: str) -> str:
    """Which layer a changed file belongs to."""
    p = path.replace("\\", "/")
    name = p.rsplit("/", 1)[-1]
    if p.startswith("tests/") or name.startswith("test_"):
        return "tests"
    if (
        name in _INTERFACE_NAMES
        or p.startswith("static/")
        or name.endswith((".html", ".css", ".js"))
    ):
        return "interface"
    if _SERVICE_RE.search(p):
        return "services"
    if name.endswith(".md"):
        return "context"
    return "harness"


def commit_layer(paths: list[str]) -> str:
    """A commit belongs to the layer most of its non-test files are in; a
    commit that only touches tests is a tests commit."""
    counts: dict[str, int] = {}
    for p in paths:
        counts[layer_of(p)] = counts.get(layer_of(p), 0) + 1
    real = {k: v for k, v in counts.items() if k != "tests"}
    if not real:
        return "tests"
    order = list(LAYERS)
    return sorted(real, key=lambda k: (-real[k], order.index(k)))[0]


def default_sources() -> dict:
    h = Path.home()
    return {
        "repos": [
            ("Sensei CLI", h / "projects" / "master-ai-live"),
            ("Voice and Tahuti", h / "ai-controller"),
            ("Web app", h / "master-ai-webui-test"),
        ],
        "note_dirs": [
            h / ".claude" / "projects" / "-home-elijah" / "memory",
            h / "MD",
        ],
        "note_files": [
            h / ".hermes" / "SOUL.md",
            h / ".tahuti" / "operator_profile.md",
            h / ".master_ai_profiles" / "default" / "soul.md",
            h / ".master_ai_profiles" / "default" / "user.md",
        ],
        "skills_dir": h / ".master_ai_skills",
        "chats_dir": h / ".master_ai_chats",
    }


def window_start(scope: str, now: float | None = None) -> float:
    """Unix time the window opens: local midnight for "today", 7 days back
    for "week"."""
    now = time.time() if now is None else now
    if scope == "week":
        return now - 7 * 86400
    d = datetime.fromtimestamp(now)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _git_commits(repo: Path, since: float) -> list[dict]:
    if not (repo / ".git").exists():
        return []
    stamp = datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M:%S")
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "log",
                "HEAD",
                "--no-merges",
                f"--since={stamp}",
                "--format=%x1e%h%x1f%ct%x1f%s",
                "--name-only",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    commits = []
    for block in out.split("\x1e"):
        if not block.strip():
            continue
        head, _, files = block.partition("\n")
        parts = head.split("\x1f")
        if len(parts) != 3 or float(parts[1]) < since:
            continue
        paths = [f for f in files.splitlines() if f.strip()]
        commits.append(
            {
                "hash": parts[0],
                "time": float(parts[1]),
                "subject": parts[2],
                "paths": paths,
            }
        )
    return commits


def _describe(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        return ""
    m = re.search(r"^description:\s*(.+)$", text, re.M)
    if m:
        return m.group(1).strip().strip("\"'")[:90]
    for line in (
        text.splitlines()
    ):  # no description: use the first heading, never a stray body line
        if line.startswith("#"):
            return line.lstrip("#").strip()[:90]
    return ""


def _notes(since: float, src: dict) -> list[dict]:
    candidates: list[Path] = []
    for d in src["note_dirs"]:
        if Path(d).is_dir():
            candidates += sorted(Path(d).glob("*.md"))
    candidates += [Path(f) for f in src["note_files"]]
    skills = Path(src["skills_dir"])
    if skills.is_dir():
        candidates += sorted(skills.glob("*/SKILL.md"))
    seen, notes = set(), []
    for p in candidates:
        if ".bak" in p.name or p.name == "MEMORY.md":
            continue
        try:
            real = os.path.realpath(p)
            mtime = os.path.getmtime(real)
        except OSError:
            continue
        if real in seen or mtime < since:
            continue
        seen.add(real)
        label = p.parent.name if p.name == "SKILL.md" else p.name
        notes.append({"name": label, "desc": _describe(Path(real)), "time": mtime})
    return sorted(notes, key=lambda n: -n["time"])


def _threads(since: float, src: dict) -> list[dict]:
    d = Path(src["chats_dir"])
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.chat"):
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if mtime < since:
            continue
        try:
            first = p.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        except OSError:
            first = ""
        title = (
            re.sub(r"^(You|AI):\s*", "", re.sub(r"^\[[^\]]*\]\s*", "", first)).strip()
            or p.stem
        )
        out.append({"title": title[:70], "time": mtime})
    return sorted(out, key=lambda t: -t["time"])


def collect(since: float, sources: dict | None = None) -> dict:
    src = sources or default_sources()
    layers: dict[str, list[dict]] = {k: [] for k in LAYERS}
    for label, repo in src["repos"]:
        for c in _git_commits(Path(repo), since):
            layers[commit_layer(c["paths"])].append({**c, "repo": label})
    for items in layers.values():
        items.sort(key=lambda c: -c["time"])
    notes = _notes(since, src)
    threads = _threads(since, src)
    return {"layers": layers, "notes": notes, "threads": threads}


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(width - 1, 1)] + "…"


def render(data: dict, label: str, width: int = 100) -> str:
    layers, notes, threads = data["layers"], data["notes"], data["threads"]
    commits = sum(len(v) for v in layers.values())
    used = sum(1 for k, v in layers.items() if v and k != "tests")
    lines = [
        f"📰 What changed — {label}",
        f"   {commits} code change{'s' if commits != 1 else ''} across {used} layer"
        f"{'s' if used != 1 else ''}, {len(notes)} note{'s' if len(notes) != 1 else ''} "
        f"updated, {len(threads)} conversation{'s' if len(threads) != 1 else ''}.",
    ]
    room = width - 6
    for key, (icon, name, what) in LAYERS.items():
        if key == "threads":
            rows = [f"{t['title']}" for t in threads]
        elif key == "context":
            rows = [
                f"{n['name']}" + (f" — {n['desc']}" if n["desc"] else "") for n in notes
            ] + [
                f"{c['subject']}  ({c['repo']} {c['hash']})" for c in layers["context"]
            ]
        else:
            rows = [f"{c['subject']}  ({c['repo']} {c['hash']})" for c in layers[key]]
        if not rows:
            continue
        lines += ["", f"{icon}  {name} — {what} ({len(rows)})"]
        for r in rows[:MAX_PER_LAYER]:
            lines.append(f"   • {_fit(r, room)}")
        if len(rows) > MAX_PER_LAYER:
            lines.append(f"   … +{len(rows) - MAX_PER_LAYER} more")
    if not commits and not notes and not threads:
        lines += ["", "   Nothing changed in this window."]
    lines += [
        "",
        "   Code lines are the commit messages as written. Which model answered, and",
        "   web-app conversations, are not tracked here yet.",
    ]
    return "\n".join(lines)


def digest(
    scope: str = "today", sources: dict | None = None, now: float | None = None
) -> str:
    since = window_start(scope, now)
    label = "the last 7 days" if scope == "week" else "today"
    return render(collect(since, sources), label)


# ── the daily on/off toggle ─────────────────────────────────────────────
def _settings_path(path: Path | None) -> Path:
    return Path(path) if path else Path.home() / ".master_ai_settings"


def daily_enabled(settings_path: Path | None = None) -> bool:
    p = _settings_path(settings_path)
    value = "0"
    try:
        for line in p.read_text().splitlines():
            if line.startswith(SETTING_KEY + "="):
                value = line.split("=", 1)[1].strip()
    except OSError:
        return False
    return value == "1"


def set_daily(enabled: bool, settings_path: Path | None = None) -> None:
    p = _settings_path(settings_path)
    try:
        lines = [
            l for l in p.read_text().splitlines() if not l.startswith(SETTING_KEY + "=")
        ]
    except OSError:
        lines = []
    lines.append(f"{SETTING_KEY}={'1' if enabled else '0'}")
    p.write_text("\n".join(lines) + "\n")


def _state_path(path: Path | None) -> Path:
    return Path(path) if path else Path.home() / ".master_ai_updates_last"


def due_today(state_path: Path | None = None, now: float | None = None) -> bool:
    """True when the daily digest has not been shown yet today."""
    today = datetime.fromtimestamp(time.time() if now is None else now).strftime(
        "%Y-%m-%d"
    )
    try:
        return _state_path(state_path).read_text().strip() != today
    except OSError:
        return True


def mark_shown(state_path: Path | None = None, now: float | None = None) -> None:
    today = datetime.fromtimestamp(time.time() if now is None else now).strftime(
        "%Y-%m-%d"
    )
    _state_path(state_path).write_text(today + "\n")
