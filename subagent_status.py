"""Live registry and renderer for running sub-agents.

The CLI and TUI both read the same small board, so a sub-agent started by
`delegate_runner` shows up in the status bar and in `/agents` without either
front end knowing how the delegation works.

States are deliberately small: starting / thinking / working / done / failed.
Progress is optional. When a caller knows a fraction (turns completed over
max turns) the bar is that fraction; otherwise it is a short activity bar
that grows with elapsed time so a long silent run still reads as active.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ActiveSubagent:
    key: str
    name: str
    state: str = "running"
    activity: str = ""
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    progress: float | None = None
    detail: str = ""
    ok: bool | None = None
    finished_at: float | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def finished(self) -> bool:
        return self.finished_at is not None


class SubagentStatusBoard:
    def __init__(self, max_finished: int = 20) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, ActiveSubagent] = {}
        self._max_finished = max(1, max_finished)

    def start(
        self,
        name: str,
        *,
        activity: str = "starting",
        progress: float | None = None,
        detail: str = "",
        meta: dict[str, Any] | None = None,
    ) -> str:
        key = f"{name}:{time.time_ns()}:{len(self._items)}"
        now = time.time()
        with self._lock:
            self._items[key] = ActiveSubagent(
                key=key,
                name=name or "subagent",
                state="starting",
                activity=activity or "starting",
                started_at=now,
                updated_at=now,
                progress=progress,
                detail=detail or "",
                meta=dict(meta or {}),
            )
        return key

    def update(
        self,
        key: str,
        *,
        state: str | None = None,
        activity: str | None = None,
        progress: float | None = None,
        detail: str | None = None,
    ) -> bool:
        with self._lock:
            item = self._items.get(key)
            if item is None or item.finished:
                return False
            if state is not None:
                item.state = state
            if activity is not None:
                item.activity = activity
            if progress is not None:
                item.progress = max(0.0, min(1.0, float(progress)))
            if detail is not None:
                item.detail = detail
            item.updated_at = time.time()
            return True

    def finish(
        self,
        key: str,
        *,
        ok: bool = True,
        detail: str | None = None,
    ) -> bool:
        with self._lock:
            item = self._items.get(key)
            if item is None or item.finished:
                return False
            item.finished_at = time.time()
            item.ok = bool(ok)
            item.state = "done" if item.ok else "failed"
            if detail is not None:
                item.detail = detail
            finished = [k for k, v in self._items.items() if v.finished]
            if len(finished) > self._max_finished:
                for k in finished[: len(finished) - self._max_finished]:
                    self._items.pop(k, None)
            return True

    def snapshot(self, *, include_finished: bool = False) -> list[ActiveSubagent]:
        with self._lock:
            items = list(self._items.values())
            if not include_finished:
                items = [i for i in items if not i.finished]
            items.sort(key=lambda i: (i.started_at, i.name))
            return items

    def running(self) -> list[ActiveSubagent]:
        return [i for i in self.snapshot() if not i.finished]


_board = SubagentStatusBoard()
board = _board


def start(
    name: str,
    *,
    activity: str = "starting",
    progress: float | None = None,
    detail: str = "",
    meta: dict[str, Any] | None = None,
) -> str:
    return _board.start(
        name,
        activity=activity,
        progress=progress,
        detail=detail,
        meta=meta,
    )


def update(
    key: str,
    *,
    state: str | None = None,
    activity: str | None = None,
    progress: float | None = None,
    detail: str | None = None,
) -> bool:
    return _board.update(
        key,
        state=state,
        activity=activity,
        progress=progress,
        detail=detail,
    )


def finish(key: str, *, ok: bool = True, detail: str | None = None) -> bool:
    return _board.finish(key, ok=ok, detail=detail)


def snapshot(*, include_finished: bool = False) -> list[ActiveSubagent]:
    return _board.snapshot(include_finished=include_finished)


def running() -> list[ActiveSubagent]:
    return _board.running()


def reset() -> None:
    """Clear the board. Tests and one-shot diagnostics only."""
    with _board._lock:
        _board._items.clear()


def format_bar(fraction: float, cells: int = 10) -> str:
    try:
        value = float(fraction)
    except (TypeError, ValueError):
        value = 0.0
    value = max(0.0, min(1.0, value))
    filled = int(round(cells * value))
    return f"{'█' * filled}{'░' * (cells - filled)}"


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}:{rest:02d}"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}"


def _shorten(text: str, width: int) -> str:
    text = " ".join(str(text or "").split())
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return "…"
    return text[: width - 1] + "…"


def _bar_for(item: ActiveSubagent, now: float) -> tuple[str, str]:
    if item.progress is not None:
        return format_bar(item.progress), f"{int(item.progress * 100):3d}%"
    # No explicit progress: an activity bar. It should move with time, not
    # pretend to know a completion percentage.
    elapsed = max(0.0, now - item.started_at)
    fraction = min(0.9, 0.12 + elapsed / 180.0)
    return format_bar(fraction), "live"


def _entry_line(
    item: ActiveSubagent, width: int, now: float, *, expanded: bool = False
) -> str:
    bar, pct = _bar_for(item, now)
    elapsed = format_elapsed(now - item.started_at)
    state = item.state if len(item.state) <= 10 else item.state[:9] + "…"
    name_width = max(10, min(28, width // 4))
    overhead = 2 + name_width + 1 + 10 + 1 + 12 + 1 + 4 + 2 + 6 + 2
    activity_width = max(8, width - overhead)
    name = _shorten(item.name, name_width)
    activity = _shorten(item.activity or "working", activity_width)
    line = (
        f"  {name:<{name_width}} {state:<10} [{bar}] {pct:>4}  {elapsed:>6}  {activity}"
    )
    if expanded and item.detail:
        line += f"\n      {_shorten(item.detail, max(20, width - 8))}"
    return line


def render_status_lines(
    width: int = 100,
    *,
    include_finished: bool = False,
    board: SubagentStatusBoard | None = None,
) -> list[str]:
    """Compact status-bar block: one line per running sub-agent."""
    bd = board or _board
    now = time.time()
    items = bd.snapshot(include_finished=include_finished)
    active = [i for i in items if not i.finished]
    if not active:
        return []
    width = max(40, int(width))
    lines = [f"SUBAGENTS · {len(active)} running"]
    lines.extend(_entry_line(i, width, now) for i in active)
    return lines


def render_expanded(
    width: int = 120,
    *,
    include_finished: bool = True,
    board: SubagentStatusBoard | None = None,
) -> list[str]:
    """Expanded /agents view: running entries plus recent finished runs."""
    bd = board or _board
    now = time.time()
    items = bd.snapshot(include_finished=include_finished)
    active = [i for i in items if not i.finished]
    finished = [i for i in items if i.finished]
    width = max(50, int(width))
    lines = [f"SUBAGENTS · {len(active)} running / {len(finished)} recent"]
    if not active and not finished:
        lines.append("  (none)")
        return lines
    for item in active:
        lines.append(_entry_line(item, width, now, expanded=True))
    for item in finished[-5:]:
        lines.append(_entry_line(item, width, now, expanded=True))
    return lines


__all__ = [
    "ActiveSubagent",
    "SubagentStatusBoard",
    "board",
    "start",
    "update",
    "finish",
    "snapshot",
    "running",
    "reset",
    "render_status_lines",
    "render_expanded",
    "format_bar",
    "format_elapsed",
]
