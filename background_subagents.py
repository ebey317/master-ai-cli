"""Sub-agents that run beside the conversation instead of inside it.

2026-12-25 (Lijah): "make sub-agents run in the background". A SUBAGENT: goal
used to run inside the reply that asked for it, so the chat waited up to five
minutes per goal and everything the sub-agent did printed into his thread.
With the Sensei screen open, each goal now runs on its own thread:

- the chat stays free: the reply that started it goes on, and he can keep
  typing;
- what it prints goes to its own log file, not his thread (`agents log`);
- it never stops to ask him anything: a step that would ask gets the answer a
  window with nobody at it gets (master_ai._safe_input), and anything that
  lands in his approval list is counted so the result can say so;
- when it is done, its result waits in an outbox here and DONE goes on the
  input queue, so the main loop hands the result to the model as a new turn.

The running-agents bar above the input box (subagent_status) shows each one
while it works.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# Put on the input queue to wake the main loop; never typed by a person.
DONE = "\u2063subagent-done\u2063"
# Fan-out cap from Lijah's standing rule (memory: subagent limit 4).
MAX_RUNNING = 4
KEEP_LOG_DAYS = 7

_lock = threading.Lock()
_here = threading.local()  # .log, .info: the agent running on this thread
_running: dict[str, dict] = {}
_recent: list[dict] = []  # newest last, running ones included
_outbox: list[dict] = []


def in_background() -> bool:
    """True on a background sub-agent's thread (or work it handed to a pool)."""
    return getattr(_here, "log", None) is not None


class _Routed:
    """sys.stdout / sys.stderr stand-in: a background agent's writes go to its
    log file, everyone else's to the stream that was there before."""

    def __init__(self, under: Any) -> None:
        self._under = under

    def write(self, s: Any) -> Any:
        f = getattr(_here, "log", None)
        if f is None:
            return self._under.write(s)
        try:
            f.write(s)
        except Exception:
            pass
        return len(s) if s else 0

    def flush(self) -> Any:
        f = getattr(_here, "log", None)
        if f is None:
            return self._under.flush()
        try:
            f.flush()
        except Exception:
            pass
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._under, name)


def _route_output() -> None:
    for name in ("stdout", "stderr"):
        current = getattr(sys, name)
        if not isinstance(current, _Routed):
            setattr(sys, name, _Routed(current))


def carry(fn: Callable) -> Callable:
    """`fn` keeps this thread's log when another thread runs it (the cloud-call
    pool), so a background agent's model calls stay out of the thread too."""
    log, info = getattr(_here, "log", None), getattr(_here, "info", None)
    if log is None:
        return fn

    def run(*args: Any, **kwargs: Any) -> Any:
        before = getattr(_here, "log", None), getattr(_here, "info", None)
        _here.log, _here.info = log, info
        try:
            return fn(*args, **kwargs)
        finally:
            _here.log, _here.info = before

    return run


def _same_goal(a: str, b: str) -> bool:
    return " ".join(a.lower().split()) == " ".join(b.lower().split())


def refuse_reason(goal: str) -> str:
    """Why `goal` should not start now, or ""."""
    with _lock:
        if any(_same_goal(goal, i["goal"]) for i in _running.values()):
            return "the same goal is already running in the background"
        if len(_running) >= MAX_RUNNING:
            return f"{MAX_RUNNING} sub-agents are already running"
    return ""


def _log_path(log_dir: Path, goal: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:40] or "subagent"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = log_dir / f"{stamp}-{slug}.log"
    n = 2
    while path.exists():
        path = log_dir / f"{stamp}-{slug}-{n}.log"
        n += 1
    return path


def _prune(log_dir: Path) -> None:
    cutoff = time.time() - KEEP_LOG_DAYS * 86400
    try:
        for old in log_dir.glob("*.log"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
    except OSError:
        pass


def start(
    goal: str,
    *,
    run: Callable[[str], dict],
    wake: Callable[[], Any],
    log_dir: Path,
) -> dict:
    """Run `run(goal)` on its own thread; call `wake()` when its result is in
    the outbox. Returns the run's record (goal, log, started, ...)."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    _prune(log_dir)
    info: dict[str, Any] = {
        "goal": goal,
        "log": _log_path(log_dir, goal),
        "started": time.time(),
        "finished": None,
        "ok": None,
        "queued": [],
    }
    key = f"{info['started']:.6f}:{id(info)}"
    with _lock:
        _running[key] = info
        _recent.append(info)
        del _recent[:-20]
    _route_output()
    threading.Thread(
        target=_work, args=(key, info, run, wake), name="subagent", daemon=True
    ).start()
    return info


def _work(key: str, info: dict, run: Callable[[str], dict], wake: Callable) -> None:
    result: dict[str, Any] = {}
    try:
        with open(info["log"], "a", encoding="utf-8", errors="replace") as f:
            f.write(f"goal: {info['goal']}\n")
            f.write(f"started: {time.strftime('%Y-%m-%d %I:%M:%S %p')}\n\n")
            f.flush()
            _here.log, _here.info = f, info
            try:
                result = run(info["goal"]) or {}
            except Exception as e:
                result = {"ok": False, "summary": f"{type(e).__name__}: {e}"}
            finally:
                _here.log, _here.info = None, None
            f.write(
                f"\nfinished: {time.strftime('%Y-%m-%d %I:%M:%S %p')}"
                f"  ok={bool(result.get('ok'))}\n"
            )
    except Exception as e:  # the log itself could not be written
        _here.log, _here.info = None, None
        if not result:
            result = {"ok": False, "summary": f"{type(e).__name__}: {e}"}
    info["finished"] = time.time()
    info["ok"] = bool(result.get("ok"))
    with _lock:
        _running.pop(key, None)
        _outbox.append({"info": info, "result": result})
    try:
        wake()
    except Exception:
        pass


def note_queued(what: str) -> None:
    """A step of the agent on this thread went to the approval list."""
    info = getattr(_here, "info", None)
    if info is not None:
        with _lock:
            info["queued"].append(str(what)[:200])


def has_results() -> bool:
    with _lock:
        return bool(_outbox)


def take_results() -> list[dict]:
    with _lock:
        done, _outbox[:] = list(_outbox), []
    return done


def running() -> list[dict]:
    with _lock:
        return sorted(_running.values(), key=lambda i: i["started"])


def recent() -> list[dict]:
    """Every run this window remembers, oldest first (running ones too)."""
    with _lock:
        return list(_recent)


def _elapsed(info: dict) -> str:
    seconds = int((info.get("finished") or time.time()) - info["started"])
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds >= 60 else f"{seconds}s"


def headline(item: dict) -> str:
    """One line for the thread when a result comes back."""
    info, result = item["info"], item["result"]
    goal = " ".join(info["goal"].split())
    if len(goal) > 70:
        goal = goal[:69] + "…"
    if result.get("ok"):
        return f"finished in {_elapsed(info)}: {goal}"
    return f"stopped after {_elapsed(info)}: {goal}"


def result_message(items: list[dict]) -> str:
    """What the model is handed when results come back (a user-role turn)."""
    parts = []
    for item in items:
        info, res = item["info"], item["result"]
        summary = str(res.get("summary") or res.get("stderr") or "no result")
        part = (
            f"[SUBAGENT RESULT] goal={info['goal']!r} ok={bool(res.get('ok'))}\n"
            f"It ran in the background for {_elapsed(info)} while the "
            "conversation went on.\n"
            f"{summary[:2000]}\n"
            f"workdir: {res.get('workdir', '')}\n"
            f"stdout:\n{str(res.get('stdout', ''))[:2000]}"
        )
        if info["queued"]:
            part += (
                f"\n{len(info['queued'])} step(s) it wanted are waiting for the "
                "user's OK in the approval list (the user types: pending): "
                + "; ".join(info["queued"][:5])
            )
        parts.append(part)
    return (
        "\n\n".join(parts)
        + "\n\nThe sub-agent result above just came back. Tell the user in plain "
        "words what it found or did. If more work is needed, emit the next "
        "directive."
    )


def started_note(started: list[str], refused: list[tuple[str, str]]) -> str:
    """What the model is told right after it asks for sub-agents."""
    lines = []
    for goal in started:
        lines.append(f"[SUBAGENT STARTED] goal={goal!r}")
    for goal, why in refused:
        lines.append(f"[SUBAGENT NOT STARTED] goal={goal!r}: {why}")
    if started:
        lines.append(
            "These run in the background now. Each result will come back later "
            "as its own message. Don't wait for them, don't redo their work and "
            "don't ask for them again: tell the user in one short line what you "
            "started (for example: 'A sub-agent is looking into that in the "
            "background; its answer will show up here.'), never that it is done, "
            "then go on with anything else they asked."
        )
    return "\n".join(lines)


def run_lines(width: int = 100) -> list[str]:
    """The `agents` view's list of background runs, newest first, numbered
    the way `agents log <n>` takes them."""
    runs = list(reversed(recent()))
    if not runs:
        return []
    goal_width = max(20, min(70, width - 34))
    lines = ["Background runs (newest first):"]
    for n, info in enumerate(runs, 1):
        state = (
            "running"
            if info["finished"] is None
            else ("done" if info["ok"] else "stopped")
        )
        goal = " ".join(info["goal"].split())
        if len(goal) > goal_width:
            goal = goal[: goal_width - 1] + "…"
        lines.append(f"  {n:>2}  {state:<8}{_elapsed(info):>6}  {goal:<{goal_width}}")
    lines.append("  agents log <n> shows what one printed (1 = newest).")
    return lines


def log_tail(n: int = 1, lines: int = 60) -> tuple[dict | None, list[str]]:
    """Run number `n` (1 = newest) and the last `lines` lines of its log."""
    runs = list(reversed(recent()))
    if not 1 <= n <= len(runs):
        return None, []
    info = runs[n - 1]
    try:
        text = Path(info["log"]).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return info, [f"(its log can't be read: {e})"]
    return info, text.splitlines()[-lines:]


def reset() -> None:
    """Tests: forget every run."""
    with _lock:
        _running.clear()
        _recent.clear()
        _outbox.clear()
