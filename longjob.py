"""Keep a long job running: step budget, patient retries, context trimming.

Sensei's tool loop used to end a job at 60 steps, whenever the conversation
filled up, or after two back-to-back empty replies from the model. These
helpers replace each of those stops. Nothing here imports master_ai.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "")))
    except ValueError:
        return default


MAX_STEPS = _env_int("MASTER_AI_MAX_STEPS", 300)
MAX_SECONDS = _env_int("MASTER_AI_MAX_JOB_MINUTES", 180) * 60
RETRY_DELAYS = (3.0, 10.0, 30.0, 60.0, 120.0)
REPEAT_LIMIT = 5

_KEEP_RECENT = 12
_HEAD, _TAIL = 300, 200
_DIRECTIVES = (
    "RUN:",
    "RUNTERM:",
    "READ:",
    "SEARCH:",
    "EDIT:",
    "CREATE:",
    "FETCH:",
    "BROWSER:",
)


def ask_with_patience(
    call: Callable[[], str | None],
    stop: threading.Event,
    give_up: Callable[[], bool] = lambda: False,
    notify: Callable[[int, float], None] = lambda attempt, delay: None,
    delays: tuple[float, ...] = RETRY_DELAYS,
) -> str | None:
    """Call the model, waiting longer between tries while it returns nothing.

    `stop` ends the wait at once. `give_up` is for failures that retrying
    cannot fix (a privacy block, say).
    """
    reply = call()
    for attempt, delay in enumerate(delays, 1):
        if reply or give_up():
            break
        notify(attempt, delay)
        if stop.wait(delay):
            break
        reply = call()
    return reply


def _is_tool_output(message: dict) -> bool:
    return message.get("role") == "user" and str(
        message.get("content") or ""
    ).startswith("[")


def _size(history: list) -> int:
    return sum(
        len(str(m.get("content") or "")) for m in history if m.get("role") != "system"
    )


def shrink(history: list, target_chars: int, keep_recent: int = _KEEP_RECENT) -> int:
    """Make room mid-job. Returns the number of characters freed.

    Older tool output is cut to its start and end; if that is not enough the
    oldest tool steps are dropped. What the user typed, the system prompt and
    the most recent messages are never touched.
    """
    before = _size(history)
    old = [m for m in history if m.get("role") != "system"][:-keep_recent]
    for message in old:
        if _size(history) <= target_chars:
            break
        text = str(message.get("content") or "")
        if len(text) <= _HEAD + _TAIL + 100:
            continue
        if _is_tool_output(message) or message.get("role") == "assistant":
            cut = len(text) - _HEAD - _TAIL
            message["content"] = (
                f"{text[:_HEAD]}\n…[{cut} characters of older output trimmed]…\n"
                f"{text[-_TAIL:]}"
            )
    for message in old:
        if _size(history) <= target_chars:
            break
        if _is_tool_output(message) or message.get("role") == "assistant":
            history.remove(message)
    return before - _size(history)


class RepeatGuard:
    """Spot a job going in circles: the same action with the same result."""

    def __init__(self, limit: int = REPEAT_LIMIT) -> None:
        self.limit = limit
        self._last: tuple[str, str] | None = None
        self._count = 0

    def stuck(self, reply: str, history: list) -> bool:
        lines = [ln.strip() for ln in (reply or "").splitlines()]
        action = "\n".join(ln for ln in lines if ln.startswith(_DIRECTIVES))
        result = next(
            (str(m["content"]) for m in reversed(history) if _is_tool_output(m)), ""
        )
        key = (action or " ".join((reply or "").split()), result)
        self._count = self._count + 1 if key == self._last else 1
        self._last = key
        return self._count >= self.limit
