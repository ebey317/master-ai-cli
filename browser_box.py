"""browser_box — the browser, in a box, in the thread.

2026-12-13. Elijah: "terminal agents need to do like web agents when it
comes to the browser. They need to be able to open that browser up in the
thread... the browser in a box in the thread."

A web chat can embed a live page; a terminal can only draw text and
colour. So after each headless browser step, Sensei draws the page as a
picture made of "▀" half-blocks (each terminal cell shows two pixels: the
top one as the text colour, the bottom one as the background) inside a
rounded frame with the page title on top and the address underneath. 24-bit
colour works in gnome-terminal and through tmux/aoe, and Sensei's TUI
already renders at 24-bit.

The full-size screenshot is saved too, and its file:// address goes under
the box (Ctrl+click opens it in gnome-terminal).

Pure function of the PNG bytes: no browser, no network, easy to test.
"""

from __future__ import annotations

import io
from pathlib import Path

ESC = "\x1b"
RESET = f"{ESC}[0m"
FRAME = f"{ESC}[38;5;245m"  # soft grey border
TITLE = f"{ESC}[1;38;5;255m"
DIM = f"{ESC}[38;5;245m"
MIN_COLS = 24
MAX_COLS = 96


def _cut(text: str, width: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[: max(width - 1, 0)] + "…"


def picture(png: bytes, cols: int) -> list[str]:
    """The image as rows of half-blocks, exactly `cols` cells wide."""
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = img.size
    rows = max(1, round(h / w * cols / 2))  # terminal cells are ~2:1 tall
    img = img.resize((cols, rows * 2), Image.Resampling.LANCZOS)
    raw = img.tobytes()  # RGB, row after row

    def rgb(x: int, y: int) -> str:
        i = (y * cols + x) * 3
        return f"{raw[i]};{raw[i + 1]};{raw[i + 2]}"

    out = []
    for y in range(0, rows * 2, 2):
        cells = []
        for x in range(cols):
            cells.append(f"{ESC}[38;2;{rgb(x, y)};48;2;{rgb(x, y + 1)}m▀")
        out.append("".join(cells) + RESET)
    return out


def render(
    png: bytes,
    title: str = "",
    url: str = "",
    width: int = 80,
    indent: str = "",
    shot_path: str | Path | None = None,
) -> str:
    """The whole box: ╭─ title ─╮ / picture / ├ address ┤ / ╰──╯ / ↗ file link.

    `width` is the panel width available; every line, indent included, fits
    inside it so the TUI never re-wraps (and breaks) a picture row."""
    inner = max(MIN_COLS, min(MAX_COLS, width - len(indent) - 2))
    head = _cut(f" 🌐 {title or 'page'} ", inner - 2)
    # the globe is 2 columns wide but 1 character long
    head_w = len(head) + 1
    lines = [
        f"{indent}{FRAME}╭─{TITLE}{head}{FRAME}{'─' * max(inner - 1 - head_w, 0)}╮{RESET}"
    ]
    for row in picture(png, inner):
        lines.append(f"{indent}{FRAME}│{RESET}{row}{FRAME}│{RESET}")
    addr = _cut(url, inner - 2)
    lines.append(
        f"{indent}{FRAME}├ {DIM}{addr}{FRAME}{' ' * max(inner - 1 - len(addr), 0)}┤{RESET}"
    )
    lines.append(f"{indent}{FRAME}╰{'─' * inner}╯{RESET}")
    if shot_path:
        # A bare file:// address: gnome-terminal makes it Ctrl+clickable on
        # its own, and it passes through prompt_toolkit untouched (an OSC 8
        # hyperlink escape might not).
        lines.append(f"{indent}{DIM}  ↗ {Path(shot_path).resolve().as_uri()}{RESET}")
    return "\n".join(lines)
