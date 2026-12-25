"""State of play — what Lijah is working on, where it is stuck, and how far.

2026-12-24: the thinking layer had no memory of what it already suggested or
whether anything moved. A suggestion like "the store is dark" reads the same
every week. This file is the memory: each active project, its lane, the last
step suggested, how long it has been stuck, and the distance to done.

Read-only for the composer: it never writes here. The wake loop and the
operator write here. The composer only reads it to ask "what changed since the
last time?" and to write distance into the nudge.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

_STATE_PATH = Path.home() / "master-ai-cli" / "memory" / "state-of-play.json"


@dataclass
class Project:
    """One thing Lijah is working on, or ignoring, or done with."""

    name: str  # e.g. "Gumroad store"
    lane: str  # money / school / people / built / life / mind
    source: str = ""  # where the detector first found it
    status: str = "active"  # active / stalled / dropped / done
    last_suggested: str = ""  # ISO date, empty = never
    last_step: str = ""  # what the last nudge said to do
    stuck_for_days: int = 0
    distance: str = ""  # human distance, e.g. "3 flips from live"
    next_date: str = ""  # deadline if known, ISO
    why: str = ""  # one-line reminder, e.g. "products built but never published"
    updated: str = field(default_factory=lambda: datetime.now().isoformat()[:10])

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items()}

    @classmethod
    def from_dict(cls, d: dict) -> Project:
        # Ignore unknown keys so the file stays forward-compatible.
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in known})


def _load_raw() -> dict[str, dict]:
    if not _STATE_PATH.exists():
        return {}
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def load() -> dict[str, Project]:
    """Every active project, keyed by name. Done and dropped ones are pruned
    by default; call load_all() if you need them."""
    raw = _load_raw()
    return {
        k: Project.from_dict(v)
        for k, v in raw.items()
        if v.get("status") not in ("done", "dropped")
    }


def load_all() -> dict[str, Project]:
    """Including done and dropped, for audit and pruning."""
    raw = _load_raw()
    return {k: Project.from_dict(v) for k, v in raw.items()}


def save(projects: dict[str, Project]) -> None:
    """Write the whole set back."""
    _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v.to_dict() for k, v in projects.items()}
    _STATE_PATH.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def upsert(name: str, **kwargs) -> Project:
    """Create or update one project and save."""
    all_p = load_all()
    if name in all_p:
        p = all_p[name]
        for k, v in kwargs.items():
            if hasattr(p, k):
                setattr(p, k, v)
        p.updated = datetime.now().isoformat()[:10]
    else:
        p = Project(name=name, **kwargs)
        all_p[name] = p
    save(all_p)
    return p


def advance(name: str, step_taken: str = "") -> None:
    """Mark that the last suggested step was taken. Resets stuck counter,
    updates distance if provided."""
    all_p = load_all()
    p = all_p.get(name)
    if not p:
        return
    p.status = "active"
    p.stuck_for_days = 0
    p.last_step = step_taken or p.last_step
    p.updated = datetime.now().isoformat()[:10]
    save(all_p)


def stall(name: str, days: int | None = None) -> None:
    """Increment stuck counter; if it crosses a threshold, mark stalled."""
    all_p = load_all()
    p = all_p.get(name)
    if not p:
        return
    p.stuck_for_days = (p.stuck_for_days + 1) if days is None else days
    if p.stuck_for_days >= 14:
        p.status = "stalled"
    p.updated = datetime.now().isoformat()[:10]
    save(all_p)


def drop(name: str) -> None:
    """Operator said no; remove from active view but keep in the file."""
    upsert(name, status="dropped")


def done(name: str) -> None:
    """Project finished."""
    upsert(name, status="done", stuck_for_days=0)


def prune(done_older_than_days: int = 30) -> int:
    """Remove done projects whose updated date is older than N days.
    Returns how many were removed."""
    all_p = load_all()
    cutoff = (datetime.now() - timedelta(days=done_older_than_days)).isoformat()[:10]
    to_remove = [
        k
        for k, v in all_p.items()
        if v.status == "done" and v.updated and v.updated < cutoff
    ]
    for k in to_remove:
        del all_p[k]
    if to_remove:
        save(all_p)
    return len(to_remove)


def distance_line(name: str) -> str:
    """One sentence of context for the composer, or empty."""
    p = load().get(name)
    if not p:
        return ""
    parts: list[str] = []
    if p.stuck_for_days > 7:
        parts.append(f"stuck for {p.stuck_for_days} days")
    if p.distance:
        parts.append(p.distance)
    if p.next_date:
        parts.append(f"due {p.next_date}")
    if not parts:
        return ""
    return f"({p.name}: {'; '.join(parts)})"


def context_for_composer(evidence: str, source: str = "") -> str:
    """Append state-of-play context to the evidence the composer already has.

    The composer receives the detector's evidence (mail excerpt, repo state,
    etc.). This adds the project's memory: how long it has been stuck and
    what the human distance is. That turns "the store is dark" into
    "the store is dark, stuck for 8 weeks, 2 clicks from live."
    """
    # Try to find a project whose source matches.
    projects = load()
    for p in projects.values():
        if p.source and p.source in (source or ""):
            dl = distance_line(p.name)
            if dl:
                return f"{evidence.strip()}\n\nState of play: {dl}"
    # No matching project: evidence travels unchanged.
    return evidence
