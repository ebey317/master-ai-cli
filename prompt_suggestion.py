"""Next-prompt suggestions: the message the user is most likely to type next.

After a turn ends with a text reply, Sensei asks one small side question:
"what will the user type next?" The answer shows as faint ghost text in the
empty input box; Tab on an empty box fills it in, Enter then sends it.
Typing anything else makes it disappear. Nothing is added to the chat
history and nothing is ever run.

Approach taken from Hermes Agent's agent/prompt_suggestion.py (MIT License,
Copyright (c) 2025 Nous Research): the same prediction prompt, the same
clean-up rules (labels, quotes, the assistant's own voice, NONE, length
caps) and the same back-off when suggestions keep going unused. Sensei asks
whichever free cloud lane is live instead of the session's own model, so a
guess never costs paid tokens or holds a local model's slot.

Off switch: SENSEI_PROMPT_SUGGESTIONS=0.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_CHARS = 120
MAX_WORDS = 14
MIN_WORDS = 2
# Turns of chat (user + assistant messages) the predictor reads, and how much
# of each, so the side question stays small.
CONTEXT_MESSAGES = 8
CONTEXT_CHARS_EACH = 600
# After this many unused suggestions in a row, only guess every Nth turn
# until one is taken again: an unused guess still costs a request.
BACKOFF_AFTER = 20
NOTES_CHARS = 1500  # saved notes on where the chat left off, after a restart
BACKOFF_EVERY = 10

PROMPT = (
    "Predict the next message the user will type in this chat, in their own voice. "
    "Reply with only that message: one line of 2 to 12 words, no quotes, no tools. "
    "Reply NONE only if there is no plausible follow-up."
)

_LABEL = re.compile(r"^(?:suggestion|prediction|next|user|me)\s*:\s*", re.IGNORECASE)
# The assistant talking, not the user: "I'll run it", "Let me check", ...
_ASSISTANT_VOICE = re.compile(
    r"^(?:i'll|i will|let me|here's|here is|you can|you could|you should|sure|okay, i)\b",
    re.IGNORECASE,
)
_NO_ANSWER = frozenset({"none", "no suggestion", "nothing", "n/a"})
_DIRECTIVE = re.compile(r"\b(?:RUN|RUNTERM|READ|CREATE|EDIT|SEND_EMAIL|FBPOST)\s*:")


def enabled() -> bool:
    flag = os.environ.get("SENSEI_PROMPT_SUGGESTIONS", "1").strip().lower()
    return flag not in {"0", "false", "off", "no"}


def _text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    return content.strip() if isinstance(content, str) else ""


def worth_predicting(history: list) -> bool:
    """The turn ended on a text reply and the chat has some history."""
    chat = [
        m
        for m in history
        if isinstance(m, dict) and m.get("role") in ("user", "assistant")
    ]
    if not chat or chat[-1].get("role") != "assistant" or not _text(chat[-1]):
        return False
    return sum(1 for m in chat if m.get("role") == "assistant") >= 2


def build_messages(history: list, notes: str = "") -> list[dict]:
    chat = [
        m
        for m in history
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and _text(m)
    ][-CONTEXT_MESSAGES:]
    transcript = "\n\n".join(
        f"{m['role']}: {_text(m)[:CONTEXT_CHARS_EACH]}" for m in chat
    )
    head = PROMPT
    if notes.strip():
        head += (
            "\n\nNotes saved before a restart, on where the chat left off:"
            f"\n\n{notes.strip()[:NOTES_CHARS]}"
        )
    return [{"role": "user", "content": f"{head}\n\nChat so far:\n\n{transcript}"}]


def clean(raw: Any) -> str | None:
    """One plain line in the user's voice, or None when the answer is unusable."""
    if not isinstance(raw, str):
        return None
    lines = [ln.strip() for ln in raw.strip().splitlines() if ln.strip()]
    if not lines:
        return None
    text = _LABEL.sub("", lines[0]).strip()
    text = text.strip("\"'`“”‘’").strip()
    if text.lower().rstrip(".!") in _NO_ANSWER:
        return None
    if _ASSISTANT_VOICE.match(text) or _DIRECTIVE.search(text):
        return None
    words = text.split()
    if not (MIN_WORDS <= len(words) <= MAX_WORDS) or len(text) > MAX_CHARS:
        return None
    return text


def taken(user_text: str, offered: str) -> bool:
    """True when the user's message starts with the suggestion (taken, maybe extended)."""
    text, guess = (user_text or "").strip().casefold(), (offered or "").casefold()
    if not guess:
        return False
    return text == guess or (text.startswith(guess) and not text[len(guess)].isalnum())


@dataclass
class Backoff:
    offered: str | None = None  # the suggestion last shown
    misses: int = 0  # shown suggestions in a row the next message did not use
    skipped: int = 0  # turns since the back-off began

    def score(self, last_user_text: str) -> None:
        """Settle the last shown suggestion against what the user actually sent."""
        offered, self.offered = self.offered, None
        if offered is None:
            return
        if taken(last_user_text, offered):
            self.misses = self.skipped = 0
        else:
            self.misses += 1

    def due(self) -> bool:
        if self.misses < BACKOFF_AFTER:
            return True
        self.skipped += 1
        return self.skipped % BACKOFF_EVERY == 0


def predict(
    history: list, ask: Callable[[list[dict]], Any], notes: str = ""
) -> str | None:
    """Ask once for the next prompt; return the cleaned suggestion or None."""
    try:
        return clean(ask(build_messages(history, notes)))
    except Exception:
        return None
