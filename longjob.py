"""Keep a long job running: step budget, patient retries, context trimming.

Sensei's tool loop used to end a job at 60 steps, whenever the conversation
filled up, or after two back-to-back empty replies from the model. These
helpers replace each of those stops. Nothing here imports master_ai.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable

# 2026-12-29, live: "walk me through" got the whole answer `<tool_call>` --
# the model opened a native tool call and the reply stopped there. It is not
# empty, so the retry never fired and the stub was shown as the answer. A
# reply made only of tool-call tags carries nothing; treat it as empty.
_DEAD_STUB = re.compile(
    r"^\s*(?:</?\s*(?:tool_calls?|function_calls?|invoke|tool_use)\s*>|<\|tool_call\|>|\s)+\s*$",
    re.IGNORECASE,
)


def usable(reply: str | None) -> str | None:
    """The reply, or None when it is empty or only an unfinished tool-call tag."""
    if not reply or _DEAD_STUB.match(reply):
        return None
    return reply


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "")))
    except ValueError:
        return default


# 2026-12-28: 300 -> 40. At ~3s a step, 300 meant ~15 minutes of paid calls
# on one message, each resending the whole growing history (a live run went
# 123k -> 180k characters in 90 seconds). A real long job can still raise it.
MAX_STEPS = _env_int("MASTER_AI_MAX_STEPS", 40)
MAX_SECONDS = _env_int("MASTER_AI_MAX_JOB_MINUTES", 180) * 60
RETRY_DELAYS = (3.0, 10.0, 30.0, 60.0, 120.0)
# The mid-chain "model came back empty" retry re-runs the WHOLE model chain
# (primary + every backup) each time. Five of those on a dead chain was the
# on-screen "answering with backup" x5 loop. Three attempts total, then stop:
# the first call, a retry at 3s, one more at 10s.
CONTINUATION_RETRY_DELAYS = RETRY_DELAYS[:2]
REPEAT_LIMIT = 5
# A step "failed" when any command in it came back [TOOL FAILED]. Stop when
# FAIL_LIMIT of the last FAIL_WINDOW steps failed. Not "N in a row": a live
# runaway went fail, ok, ok, fail, fail - a streak counter never fired.
FAIL_WINDOW = _env_int("MASTER_AI_FAIL_WINDOW", 5)
FAIL_LIMIT = _env_int("MASTER_AI_FAIL_LIMIT", 3)
_FAILED_PREFIX = "[TOOL FAILED]"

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
    reply = usable(call())
    for attempt, delay in enumerate(delays, 1):
        if reply or give_up():
            break
        notify(attempt, delay)
        if stop.wait(delay):
            break
        reply = usable(call())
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


class FailGuard:
    """Spot a job that keeps failing while changing its commands each time.

    RepeatGuard only fires on the exact same action with the exact same
    result; a model that varies its commands slips past it. This counts
    failed steps in a sliding window instead.

    Call `step(history)` once after each step's directives have run. It looks
    only at tool-output messages it has not seen before (held by identity,
    so `shrink()` trimming older messages cannot make it recount them).
    """

    def __init__(self, window: int = FAIL_WINDOW, limit: int = FAIL_LIMIT) -> None:
        self.window = max(1, window)
        self.limit = max(1, min(limit, self.window))
        self._seen: dict[int, dict] = {}
        self._recent: list[bool] = []

    @property
    def failed_recently(self) -> int:
        return sum(self._recent)

    def step(self, history: list) -> bool:
        new = [
            m for m in history if _is_tool_output(m) and self._seen.get(id(m)) is not m
        ]
        for m in new:
            self._seen[id(m)] = m
        failed = any(
            str(m.get("content") or "").startswith(_FAILED_PREFIX) for m in new
        )
        self._recent = (self._recent + [failed])[-self.window :]
        return failed and self.failed_recently >= self.limit
