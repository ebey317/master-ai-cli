"""Print-and-exit forms of commands that wait for a live screen.

New terminal windows are off (2026-12-13), so a command that waits for a
person at a screen has nowhere to go. Most of them have a form that prints once
and exits, which is how Claude Code's own shell runs them: drop the pager, read
the last lines instead of following, take one snapshot instead of a live view.
Sensei's run_command already runs captured with no keyboard and a time limit,
so that form can simply run there (Lijah, 2026-12-24: route around it, so a
terminal is not needed).

rewrite() returns that form, or None when a piece of the command has none (an
editor, a login shell, a database prompt): those still need the user's own
terminal. already_prints() says when a screen program was asked for its
printing form already, so it is not mistaken for the live one.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterable

PAGERS = frozenset({"less", "more", "most"})
LIVE_VIEWS = frozenset({"top", "htop", "btop", "atop"})
EDITORS = frozenset({"nano", "vim", "vi", "nvim", "emacs", "pico"})
SNAPSHOT = "top -b -n 1"
TAIL_LINES = "50"

_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_FOLLOW_RE = re.compile(r"(?<=\s)(?:--follow(?:=\S+)?|--retry|-[fF]+)(?=\s|$)")
_FOLLOW_IN_GROUP_RE = re.compile(r"(?<=\s)-([A-Za-z]*)[fF]([A-Za-z0-9]*)(?=\s|$)")
_HAS_COUNT_RE = re.compile(r"(?<=\s)(?:-n\s*\S|--lines(?:=|\s)\S|-\d+(?=\s|$))")
_OPTION_RE = re.compile(r"\s+[-+]\S*")
_WATCH_VALUE_FLAGS = frozenset({"-n", "--interval", "-q", "--equexit"})

# A refusal hint per kind of program that has no printing form.
NO_FORM_HINTS = {
    "editor": "an editor waits for typing. To read the file use READ; to change "
    "it use EDIT or CREATE.",
    "ssh": "an ssh login waits for typing. Give it a command to run and "
    "-o BatchMode=yes, like ssh -o BatchMode=yes HOST 'uptime'.",
    "database": "a database prompt waits for typing. Pass the query, like "
    "sqlite3 DB 'select ...', psql -c '...', or mysql -e '...'.",
    "visual": "it draws on the screen and never exits, and new terminal windows "
    "are off. Ask the user to run it in their own terminal.",
}


def visual_word_in(text: object, words: Iterable[str] | None) -> bool:
    """One of the screen-animation `words` in `text`. A short word like "rain"
    only counts where a word starts: "brain", "train" and "terrain" are not
    rain. On 2026-12-24 "-iname '*brain*'" made a plain find look like an
    animation that needs its own window."""
    low = str(text or "").lower()
    for w in words or ():
        w = str(w).lower()
        if len(w) <= 4:
            if re.search(rf"(?<![a-z]){re.escape(w)}", low):
                return True
        elif w in low:
            return True
    return False


def _words(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _program(words: list[str]) -> tuple[int, str]:
    """Index and base name of the program, past any VAR=value prefixes."""
    i = 0
    while i < len(words) and _ASSIGN_RE.match(words[i]):
        i += 1
    if i >= len(words):
        return i, ""
    return i, os.path.basename(words[i]).lower()


def split_top_level(cmd: str) -> list[str]:
    """[segment, separator, segment, ...] cut at unquoted |, ||, && and ;."""
    out: list[str] = []
    cur: list[str] = []
    quote = ""
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < len(cmd):
                cur.append(cmd[i + 1])
                i += 2
                continue
            if c == quote:
                quote = ""
            i += 1
            continue
        if c == "\\" and i + 1 < len(cmd):
            cur += [c, cmd[i + 1]]
            i += 2
            continue
        if c in "'\"":
            quote = c
            cur.append(c)
            i += 1
            continue
        two = cmd[i : i + 2]
        if two in ("&&", "||"):
            out += ["".join(cur), two]
            cur = []
            i += 2
            continue
        if c in "|;":
            out += ["".join(cur), c]
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def _sqlite_has_sql(words: list[str]) -> bool:
    takes_value = {"-cmd", "-separator", "-newline", "-nullvalue", "-init"}
    positional, skip = 0, False
    for w in words[1:]:
        if skip:
            skip = False
        elif w in takes_value:
            skip = True
        elif w == "<":
            return True
        elif not w.startswith("-"):
            positional += 1
    return positional >= 2


def already_prints(segment: str) -> bool:
    """A screen program asked for its print-and-exit form already."""
    words = _words(segment)
    i, prog = _program(words)
    rest = words[i + 1 :]
    if prog in LIVE_VIEWS:
        return prog == "top" and any(w == "-b" or w.startswith("-b") for w in rest)
    if prog == "man":
        env = words[:i]
        return (
            "-P" in rest
            and rest[rest.index("-P") + 1 : rest.index("-P") + 2] == ["cat"]
            or "--pager=cat" in rest
            or any(e in ("MANPAGER=cat", "PAGER=cat") for e in env)
        )
    if prog == "sqlite3":
        return _sqlite_has_sql(words[i:])
    if prog == "psql":
        return any(
            w in ("-c", "-f", "-l", "--list") or w.startswith(("--command", "--file"))
            for w in rest
        )
    if prog == "mysql":
        return "<" in rest or any(
            w == "-e" or w.startswith(("--execute", "-e")) for w in rest
        )
    return False


def pipes_to_pager(cmd: str) -> bool:
    """Output is piped into less, more or most. Only a real | counts: one inside
    quoted search text, like rg "learn|lessons", is not a pipe."""
    pieces = split_top_level(cmd or "")
    for n in range(2, len(pieces), 2):
        if pieces[n - 1] == "|" and _program(_words(pieces[n]))[1] in PAGERS:
            return True
    return False


def follows(cmd: str) -> bool:
    """A piece of the command is tail following a file (-f, -F, -fn 50,
    --follow): it never exits, so it is waiting for a screen."""
    for seg in split_top_level(cmd or "")[0::2]:
        _, prog = _program(_words(seg))
        padded = " " + seg.strip() + " "
        if prog == "tail" and (
            _FOLLOW_RE.search(padded) or _FOLLOW_IN_GROUP_RE.search(padded)
        ):
            return True
    return False


def _tail_once(segment: str) -> str:
    text = " " + segment.strip()
    text = _FOLLOW_RE.sub("", text)
    text = _FOLLOW_IN_GROUP_RE.sub(lambda m: f"-{m.group(1)}{m.group(2)}", text)
    text = re.sub(r"(?<=\s)-(?=\s|$)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not _HAS_COUNT_RE.search(" " + text):
        text = re.sub(r"^((?:\S+=\S+\s+)*tail)\b", rf"\1 -n {TAIL_LINES}", text)
    return text


def _watch_once(words: list[str], at: int) -> str | None:
    rest: list[str] = []
    skip = False
    for w in words[at + 1 :]:
        if rest:
            rest.append(w)
        elif skip:
            skip = False
        elif w in _WATCH_VALUE_FLAGS:
            skip = True
        elif w.startswith("-"):
            continue
        else:
            rest.append(w)
    # watch hands its words to sh -c joined by spaces, so this is what it runs.
    return " ".join(rest) or None


def _segment_once(segment: str, piped_in: bool, last: bool) -> str | None:
    """One piece of a pipeline in its printing form; "" drops it, None: no form."""
    words = _words(segment)
    i, prog = _program(words)
    if not prog:
        return segment.strip()
    if prog in PAGERS:
        files = [w for w in words[i + 1 :] if not w.startswith(("-", "+"))]
        if not files:
            return "" if piped_in else None
        return "cat" + _OPTION_RE.sub("", " " + segment.strip().split(None, 1)[1])
    padded = " " + segment.strip() + " "
    if prog == "tail" and (
        _FOLLOW_RE.search(padded) or _FOLLOW_IN_GROUP_RE.search(padded)
    ):
        return _tail_once(segment)
    if prog in LIVE_VIEWS and not already_prints(segment):
        return SNAPSHOT + (" | head -n 40" if last else "")
    if prog == "watch":
        inner = _watch_once(words, i)
        return rewrite(inner) if inner else None
    if prog == "man" and not already_prints(segment):
        return re.sub(r"\bman\b", "man -P cat", segment.strip(), count=1)
    if prog == "ssh":
        if any(w.startswith("-t") or w == "-tt" for w in words[i + 1 :]):
            return None
        return re.sub(r"\bssh\b", "ssh -o BatchMode=yes", segment.strip(), count=1)
    if prog in EDITORS:
        return None
    if prog in ("sqlite3", "psql", "mysql") and not already_prints(segment):
        return None
    return segment.strip()


def rewrite(cmd: str) -> str | None:
    """The command in a form that prints once and exits, or None when some
    piece of it has no such form. A command with nothing to change comes back
    as it was."""
    pieces = split_top_level((cmd or "").strip())
    segments, seps = pieces[0::2], pieces[1::2]
    kept: list[tuple[str | None, str]] = []
    for n, seg in enumerate(segments):
        sep = seps[n - 1] if n else None
        if not seg.strip():
            kept.append((sep, ""))
            continue
        once = _segment_once(seg, piped_in=sep == "|", last=n == len(segments) - 1)
        if once is None:
            return None
        if once == "":
            continue
        kept.append((sep, once))
    if not kept:
        return None
    out = kept[0][1]
    for sep, seg in kept[1:]:
        out += f" {sep} {seg}" if seg else f" {sep}"
    return out.strip()


def no_form_kind(cmd: str, visual: bool) -> str:
    """Which refusal hint fits a command rewrite() could not help."""
    if visual:
        return "visual"
    _, prog = _program(_words(split_top_level(cmd.strip())[0]))
    if prog in EDITORS:
        return "editor"
    if prog == "ssh":
        return "ssh"
    if prog in ("sqlite3", "psql", "mysql"):
        return "database"
    return ""
