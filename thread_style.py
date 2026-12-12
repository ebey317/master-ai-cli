"""One look for the Sensei conversation thread.

Every reply gets a quiet header line (who, which model, when) and a coloured
gutter bar down the left edge of every line, so a long thread reads as clearly
separated turns. Pure string functions: easy to test, no terminal needed.
"""

from __future__ import annotations

import re
import time

import glyphs

RESET = "\x1b[0m"
ACCENT = "\x1b[38;5;173m"  # terracotta, the one brand accent
MUTED = "\x1b[38;5;245m"  # secondary text
STRONG = "\x1b[1;38;5;252m"  # role label

GUTTER_BAR = "┊"  # same assistant gutter the Hermes TUI uses
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def visible(text: str) -> str:
    return _ANSI.sub("", text)


GI = "🥋"


def gutter() -> str:
    """Left edge of every reply line: the bar sits in the icon column and the
    reply text starts in the shared text column (glyphs.text_column)."""
    return glyphs.tag(GUTTER_BAR, indent=glyphs.INDENT, colour=ACCENT) + glyphs.GAP


def short_model(model: str | None, width: int = 34) -> str:
    """provider/model as short as is still unambiguous (drops the :free tag
    noise only when too long, never the model name itself)."""
    m = (model or "").strip()
    if len(m) <= width:
        return m
    return m[: width - 1] + "…"


def reply_prefix(model: str | None = None, now: float | None = None) -> str:
    """Header line + the gutter that the first reply line follows."""
    stamp = time.strftime("%-I:%M %p", time.localtime(now if now else time.time()))
    parts = [f"{STRONG}SENSEI{RESET}"]  # after the gi, in the text column
    if model:
        parts.append(f"{MUTED}{short_model(model)}{RESET}")
    parts.append(f"{MUTED}{stamp}{RESET}")
    sep = f" {MUTED}·{RESET} "
    return f"\n{glyphs.tag(GI, sep.join(parts))}\n{gutter()}"


def margin_for(prefix: str | None) -> str:
    """Margin for continuation lines. Replies that use the gutter get the
    gutter again on every line; any other prefix keeps plain indentation."""
    if prefix and GUTTER_BAR in visible(prefix):
        return gutter()
    return " " * len(visible(prefix or "").rsplit("\n", 1)[-1])
