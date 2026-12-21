"""Spot Sensei's own recurring faults from its log, with no model involved.

The idle pass reads chats, so it saw each stop as a one-off and even saved the
fault as a lesson for the model to learn. A fault that keeps coming back across
separate work sessions is a bug in Sensei. This reads the log, groups the events
that interrupt a job, and reports the ones that recur, for the review inbox.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

WINDOW_S = 3 * 24 * 3600.0
SESSION_GAP_S = 30 * 60.0  # a quiet half hour separates two sessions
MIN_EVENTS = 3
MIN_SESSIONS = 2
BURST_EVENTS = 6  # this many in one session is a fault on its own
MAX_LOG_BYTES = 6_000_000
_LINE_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [AP]M)\] (.*)$")

# (what the operator is told, pattern on the log message)
_KINDS: tuple[tuple[str, re.Pattern], ...] = (
    ("file arrived without its contents", re.compile(r"^DIRECTIVE_REPAIR_MALFORMED_CREATE")),
    ("file contents rejected as broken code", re.compile(r"^TOOL_BLOCKED_VALIDATION: create_files .*(?:syntax error|not parse)")),
    ("edit arrived incomplete", re.compile(r"^DIRECTIVE_REPAIR_MALFORMED_EDIT")),
    ("command could not be read by the shell", re.compile(r"^(?:HOOK_BLOCK pre_run .*shell syntax error|TOOL_BLOCKED_VALIDATION: run\w* .*syntax)")),
    ("model sent thinking instead of an answer", re.compile(r"^CLOUD_THINKING_ONLY")),
    ("model said it would act and did nothing", re.compile(r"^STALL_REPAIR")),
    ("job stopped for repeating itself", re.compile(r"^CHAIN_REPEAT_STOP")),
    ("job gave up before finishing", re.compile(r"^CHAIN_CONTINUATION_STOP")),
    ("chat service took too long", re.compile(r"^CLOUD_HARD_TIMEOUT: _?ask_")),
)  # fmt: skip


@dataclass
class Fault:
    name: str
    count: int
    sessions: int
    first: float
    last: float
    example: str

    def summary(self) -> str:
        day = datetime.fromtimestamp
        return (
            f"happened {self.count} times in {self.sessions} session(s), "
            f"{day(self.first):%b %d %H:%M} to {day(self.last):%b %d %H:%M}. "
            f"This is likely a Sensei bug, not a lesson. Latest: {self.example}"
        )


def _tail(path: Path) -> str:
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - MAX_LOG_BYTES))
        return f.read().decode("utf-8", errors="replace")


def _events(lines: Iterable[str], since: float) -> dict[str, list[tuple[float, str]]]:
    found: dict[str, list[tuple[float, str]]] = {}
    for line in lines:
        m = _LINE_RE.match(line)
        if not m or "model=testmodel" in line:
            continue
        for name, pattern in _KINDS:
            if pattern.search(m.group(2)):
                try:
                    ts = datetime.strptime(m.group(1), "%Y-%m-%d %I:%M:%S %p")
                except ValueError:
                    break
                if ts.timestamp() >= since:
                    found.setdefault(name, []).append((ts.timestamp(), m.group(2)))
                break
    return found


def _sessions(times: list[float]) -> int:
    return 1 + sum(
        b - a > SESSION_GAP_S for a, b in zip(times, times[1:], strict=False)
    )


def recurring(
    log_path: Path, now: float, handled: dict[str, float] | None = None
) -> list[Fault]:
    """Faults that keep coming back, most frequent first. `handled` maps a fault
    name to when it was dismissed: only events after that count, so a fixed fault
    stays quiet and one that returns is reported again."""
    try:
        lines = _tail(log_path).splitlines()
    except OSError:
        return []
    out = []
    for name, events in _events(lines, now - WINDOW_S).items():
        events = sorted(e for e in events if e[0] > (handled or {}).get(name, 0.0))
        if not events:
            continue
        times = [t for t, _ in events]
        sessions = _sessions(times)
        recurs = len(events) >= MIN_EVENTS and sessions >= MIN_SESSIONS
        if recurs or len(events) >= BURST_EVENTS:
            example = " ".join(events[-1][1].split())[:140]
            out.append(Fault(name, len(events), sessions, times[0], times[-1], example))
    return sorted(out, key=lambda f: -f.count)
