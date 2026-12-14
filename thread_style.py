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


# ── Approval card ────────────────────────────────────────────────────────────
# 2026-12-12: Lijah — "if I have something that I need approved, it needs to
# be noticeable, and it's not." A request for approval is the one moment the
# agent stops and waits on the human, so it gets the loudest look in the
# thread: an amber frame, a ⚠ title on a filled band, and a terminal bell.
CARD_EDGE = "\x1b[1;38;5;214m"  # bold amber
CARD_BAND = "\x1b[1;38;5;16;48;5;214m"  # black on amber
CARD_KEY = "\x1b[1;38;5;16;48;5;255m"  # black on white key chip
BELL = "\a"


def approval_card(
    title: str,
    details: list[str],
    options: list[tuple[str, str]],
    width: int | None = None,
    bell: bool = True,
) -> str:
    """Render an approval request. `details` are plain lines (wrapped to fit);
    `options` are (key, label) pairs shown as key chips. Every line is
    framed so it reads as one block, and nothing is wider than the panel."""
    w = min(width or glyphs.screen_width(), 76)
    inner = w - 4  # "│ " + text + " │"
    pad = glyphs.INDENT

    def row(text: str = "", fill: str = "") -> str:
        vis = glyphs.cols(visible(text))
        return (
            f"{pad}{CARD_EDGE}│{RESET}{fill} {text}{fill}"
            f"{' ' * max(inner - 2 - vis, 0)} {RESET}{CARD_EDGE}│{RESET}"
        )

    lines = [f"{pad}{CARD_EDGE}╭{'─' * (inner)}╮{RESET}"]
    lines.append(row(f"⚠  APPROVAL NEEDED · {title}", fill=CARD_BAND))
    lines.append(row())
    room = inner - 2
    for d in details:
        # a long path has no spaces to wrap at; cut it so it can't overflow
        d = " ".join(
            " ".join(t[i : i + room] for i in range(0, len(t), room))
            if len(t) > room
            else t
            for t in d.split(" ")
        )
        for part in glyphs._wrap(d, room):
            lines.append(row(part))
    lines.append(row())
    chips = "   ".join(f"{CARD_KEY} {k} {RESET} {lab}" for k, lab in options)
    for part in glyphs._wrap(chips, inner - 2):
        lines.append(row(part))
    lines.append(f"{pad}{CARD_EDGE}╰{'─' * (inner)}╯{RESET}")
    return (BELL if bell else "") + "\n" + "\n".join(lines)
