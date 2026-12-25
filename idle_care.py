"""Look after the conversation while nobody is typing.

Two chores, only ever done when Master AI has been sitting at its prompt for a
while, never in the middle of a job and never at the moment you press Enter:

* compact: when the conversation has grown past a share of the model's window,
  fold the older turns into a short summary (no restart, nothing lost that the
  summary keeps).
* reload: when Master AI's own code changed on disk, load the new code now, so
  it never restarts on you in the middle of your work.

The decision lives in `plan()` (pure, easy to test); `IdleCare` is the small
timer that asks it every few seconds and hands the answer to the main loop.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

TICK = "⁣idle-care⁣"  # never typeable; tells the main loop "idle chores"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    compact_after_s: float = 6 * 60
    reload_after_s: float = 3 * 60
    compact_at: float = 0.35  # share of the context window that triggers compaction

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            compact_after_s=_env_float("MASTER_AI_IDLE_COMPACT_MIN", 6) * 60,
            reload_after_s=_env_float("MASTER_AI_IDLE_RELOAD_MIN", 3) * 60,
            # Its own setting: MASTER_AI_COMPACT_AT is the live compaction
            # point (85%, sensei_tables.py); sharing it moved both at once.
            compact_at=_env_float("MASTER_AI_IDLE_COMPACT_AT", 0.35),
        )


def plan(
    idle_s: float,
    used_chars: int,
    window_chars: int,
    code_changed: bool,
    settings: Settings | None = None,
) -> list[str]:
    """Which chores to do now, in order. Compaction first, so a reload carries
    the already-compacted conversation across."""
    settings = settings or Settings()
    chores: list[str] = []
    if (
        window_chars > 0
        and idle_s >= settings.compact_after_s
        and used_chars >= window_chars * settings.compact_at
    ):
        chores.append("compact")
    if code_changed and idle_s >= settings.reload_after_s:
        chores.append("reload")
    return chores


class IdleCare:
    """Wakes every few seconds; when the prompt has been idle long enough and
    there is something to do, drops TICK into the input queue (once per idle
    spell). The main loop does the work, so history is never touched by two
    threads at once."""

    def __init__(
        self,
        put: Callable[[str], None],
        chores_now: Callable[[float], list[str]],
        every_s: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._put = put
        self._chores_now = chores_now
        self._every = every_s
        self._clock = clock
        self._lock = threading.Lock()
        self._at_prompt = False
        self._since = clock()
        self._ticked = False
        self._due: list[str] = []
        self._stop = threading.Event()

    def at_prompt(self, waiting: bool) -> None:
        """Main loop: True just before blocking for input, False once it returns."""
        with self._lock:
            self._at_prompt = waiting
            self._since = self._clock()
            self._ticked = False

    def check(self) -> bool:
        """One look at the clock. True if a tick was sent."""
        with self._lock:
            if not self._at_prompt or self._ticked:
                return False
            idle = self._clock() - self._since
        chores = self._chores_now(idle)
        if not chores:
            return False
        with self._lock:
            if not self._at_prompt or self._ticked:
                return False
            self._ticked = True
            self._due = list(chores)
        self._put(TICK)
        return True

    def due_chores(self) -> list[str]:
        """The chores the last tick was sent for, computed at the real idle time."""
        with self._lock:
            return list(self._due)

    def start(self) -> None:
        def run() -> None:
            while not self._stop.wait(self._every):
                try:
                    self.check()
                except Exception:
                    pass

        threading.Thread(target=run, name="idle-care", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
