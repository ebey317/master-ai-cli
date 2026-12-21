"""Keep the contents of files a reply writes away from the reply clean-up code.

process_reply() runs several text repairs over a model reply (split crammed
directives, drop stuck repeated lines, strip leaked tags) and then scans it for
directives. All of that is meant for the model's own words. Applied to a CREATE
or EDIT body it corrupts the user's file: the repeated-line guard deleted every
`try:` after the first, so valid Python was rejected as "unexpected indent".

shield() swaps each body for a one-line placeholder; Bodies.restore() puts the
exact text back. continuation_request() and splice() join a reply that was cut
off at the length limit without damaging a file body that was open at the cut.
"""

from __future__ import annotations

import re

_OPEN, _CLOSE = "\ue000", "\ue001"
_PLACEHOLDER_RE = re.compile(f"{_OPEN}BODY(\\d+){_CLOSE}")
_CREATE_RE = re.compile(r"^\s*(?:<[^>]+>\s*)*CREATE(?::|\s*$)", re.IGNORECASE)
_DIRECTIVE_RE = re.compile(
    r"^\s*(?:RUN|RUNTERM|READ|CREATE|EDIT|ASK|DONE|SEARCH|REMEMBER|RUN_SKILL|MCP_CALL)"
    r"(?::|\s*$)"
)
_FENCE_RE = re.compile(r"^\s*```")
# `</br>`, `</parameter>`, and DeepSeek's marked form `</｜DSML｜ parameter>`.
_TRAILING_TAGS_RE = re.compile(
    r"(?:\s*</?\s*(?:\uff5c{1,2}DSML\uff5c{1,2}\s*)?[A-Za-z][\w:-]*\s*/?>)+\s*$"
)
_KINDS = ("CONTENT", "FIND", "REPLACE")
_MAX_OVERLAP = 40


class Bodies:
    def __init__(self) -> None:
        self._saved: list[str] = []

    def hide(self, lines: list[str]) -> str:
        self._saved.append("\n".join(lines))
        return f"{_OPEN}BODY{len(self._saved) - 1}{_CLOSE}"

    def restore(self, text: str) -> str:
        if not self._saved:
            return text
        return _PLACEHOLDER_RE.sub(self._lookup, text)

    def remove(self, text: str) -> str:
        return "\n".join(
            x for x in text.split("\n") if not _PLACEHOLDER_RE.fullmatch(x.strip())
        )

    def _lookup(self, m: re.Match) -> str:
        index = int(m.group(1))
        return self._saved[index] if index < len(self._saved) else m.group(0)


def _marker(line: str) -> str:
    return line.strip().upper()


def _find(lines: list[str], start: int, wanted: str, stop: str = "") -> int | None:
    for i in range(start, len(lines)):
        mark = _marker(lines[i])
        if mark == wanted:
            return i
        if stop and mark == stop:
            return None
    return None


def shield(reply: str) -> tuple[str, Bodies]:
    """Return (reply with every file body replaced by a placeholder, bodies)."""
    bodies = Bodies()
    lines = (reply or "").split("\n")
    if "<<<" not in (reply or "") and "```" not in (reply or ""):
        return reply, bodies
    out: list[str] = []
    after_create = False
    i = 0
    while i < len(lines):
        line = lines[i]
        mark = _marker(line)
        kind = next((k for k in _KINDS if mark == f"<<<{k}"), "")
        if kind:
            end = _find(lines, i + 1, f">>>{kind}", stop=f"<<<{kind}")
            if end is None and kind == "CONTENT":
                # Native tool calls are converted with a bare CONTENT closer.
                end = _find(lines, i + 1, "CONTENT", stop="<<<CONTENT")
            out.append(line)
            if end is None:
                # Cut off mid-file: hide the rest so nothing in it can run, and
                # leave the block open so it is reported as incomplete.
                if lines[i + 1 :]:
                    out.append(bodies.hide(lines[i + 1 :]))
                break
            out += [bodies.hide(lines[i + 1 : end]), f">>>{kind}"]
            i, after_create = end + 1, False
            continue
        if mark == ">>>CONTENT" and after_create:
            # The two markers swapped; put them back in order.
            end = _find(lines, i + 1, "<<<CONTENT")
            if end is not None:
                out += ["<<<CONTENT", bodies.hide(lines[i + 1 : end]), ">>>CONTENT"]
                i, after_create = end + 1, False
                continue
        if after_create and _FENCE_RE.match(line):
            end = next(
                (j for j in range(i + 1, len(lines)) if lines[j].strip() == "```"), None
            )
            inner = lines[i + 1 : end] if end is not None else []
            first = next((x for x in inner if x.strip()), "")
            if end is not None and inner and not _marker(first).startswith("<<<"):
                if not _DIRECTIVE_RE.match(first):
                    out += [line, bodies.hide(inner), lines[end]]
                    i = end + 1
                    continue
        if _CREATE_RE.match(line):
            after_create = True
        elif _DIRECTIVE_RE.match(line):
            after_create = False
        out.append(line)
        i += 1
    return "\n".join(out), bodies


def without_trailing_tags(command: str) -> str:
    """The command with stray markup such as `</br>` cut off its end."""
    return _TRAILING_TAGS_RE.sub("", command)


# ── joining a reply that hit the length limit ───────────────────────────
def is_open(text: str) -> bool:
    """True when `text` ends inside a file body that was never closed."""
    state = ""
    for line in text.split("\n"):
        mark = _marker(line)
        if state:
            if mark == f">>>{state}":
                state = ""
            continue
        state = next((k for k in _KINDS if mark == f"<<<{k}"), "")
    return bool(state)


def trim_to_line(text: str) -> str:
    """Drop the half-written last line, but only inside an open file body."""
    if not is_open(text) or "\n" not in text:
        return text
    kept = text.rsplit("\n", 1)[0]
    return kept if is_open(kept) else text


def continuation_request(so_far: str) -> str:
    if not is_open(so_far):
        return (
            "Continue exactly where you left off — do not repeat or "
            "re-summarize anything you already wrote above, just "
            "keep going from the precise point you stopped. End with "
            "the Summary once the full answer is actually complete."
        )
    last = so_far.rsplit("\n", 1)[-1]
    return (
        "Your reply hit the length limit in the middle of a file. The last "
        f"line received was:\n{last}\n\n"
        "Send ONLY the lines that come after that one, with their exact "
        "indentation. Do not repeat earlier lines, do not restart the file, "
        "and add no code fence or commentary. Close the file with its closing "
        "marker (for CREATE, >>>CONTENT on its own line), then carry on with "
        "any remaining steps."
    )


def splice(so_far: str, more: str) -> str:
    """Join a continuation onto a reply cut off at the length limit."""
    if not is_open(so_far):
        return f"{so_far}\n\n{more}"
    head = so_far.split("\n")
    tail = more.split("\n")
    while tail and not tail[0].strip() and len(tail) > 1 and _FENCE_RE.match(tail[1]):
        tail.pop(0)
    if tail and _FENCE_RE.match(tail[0]):
        tail.pop(0)
    restart = next(
        (i for i, x in enumerate(tail[:6]) if _marker(x) == "<<<CONTENT"), -1
    )
    if restart >= 0 and any(_CREATE_RE.match(x) for x in tail[:restart]):
        # The model started the file again: its new copy replaces the cut one.
        starts = [i for i, x in enumerate(head) if _CREATE_RE.match(x)]
        if starts:
            return "\n".join(head[: starts[-1]] + tail)
    for size in range(min(_MAX_OVERLAP, len(head), len(tail)), 0, -1):
        same = head[-size:] == tail[:size]
        if same and any(len(x.strip()) > 3 for x in tail[:size]):
            tail = tail[size:]
            break
    return "\n".join(head + tail)
