"""After a restart: was the last answer cut off, or was it finished?

A restart brings the conversation back from the saved .chat file: the whole
conversation after a code reload (2026-12-24), its summary after save +
refresh. Two rules from Lijah decide
what happens next:

- 2026-09-25: an answer the restart cut off gets finished without him
  having to type "go".
- 2026-12-24: a finished conversation is not a go-ahead. After a 3:19 PM
  reload, Sensei read "Continue automatically" as a yes to an offer nobody
  had answered ("Want me to pull one of these in?") and installed 17 skills
  plus a script in 23 skill folders. "I never gave the command."

So a window continues on its own only when the operator's last message never
got an answer. Otherwise it waits, with a suggested next prompt in the faint
input box (Lijah's idea, the same day).
"""

from __future__ import annotations

import re

# One entry per "[2026-12-24 03:19 PM] You: ..." or "... AI: ..." line;
# the lines after it, up to the next header, belong to the same entry.
_HEADER = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}(?::\d{2})? [AP]M\] (You|AI): ?(.*)$"
)
_ROLES = {"You": "user", "AI": "assistant"}
# save_session() writes a tool or subagent result as its own block:
# "[2026-12-24 09:09 PM] ── SUBAGENT ──" and the result on the lines below.
# It was a user-role message and comes back as one.
_BLOCK = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}(?::\d{2})? [AP]M\] ── [A-Z]+ ──$"
)


def chat_messages(text: str) -> list[dict]:
    """The saved .chat transcript as user/assistant messages, oldest first.

    2026-12-24: a code reload now puts these back as the conversation itself,
    so a tool or subagent result block is its own user message again, not
    text glued onto the reply before it."""
    messages: list[dict] = []
    for line in (text or "").splitlines():
        header = _HEADER.match(line)
        if header:
            messages.append(
                {"role": _ROLES[header.group(1)], "content": header.group(2)}
            )
        elif _BLOCK.match(line):
            messages.append({"role": "user", "content": ""})
        elif messages:
            messages[-1]["content"] += "\n" + line
    for message in messages:
        message["content"] = message["content"].strip()
    return messages


def answer_cut_off(messages: list[dict]) -> bool:
    """True when nothing answered the last message: the operator's request,
    or a tool result fed back while answering it, is the last thing saved.

    A chat that ends on Sensei's own reply was finished, even when that reply
    ends by offering to do more. An empty or unreadable chat also counts as
    finished, so a restart never acts on a guess."""
    return bool(messages) and messages[-1].get("role") == "user"
