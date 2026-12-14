"""Style the approval card's text without changing a single character.

A card says what is about to happen ("WHO: ... HOW: ls -la"). The words are
what the operator approves, so they are never reworded or re-flowed here:
labels get a muted bold weight, values stay bright, and a command in the
HOW line is coloured by role with the same palette the shell uses.
"""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

_ROW = re.compile(r"^([A-Z][A-Z ]{1,14}):(\s*)(.*)$")
_COMMAND_KEYS = {"HOW", "CMD", "COMMAND", "RUN"}


def _command_spans(value: str, text_hex: str) -> str:
    try:
        import shell_colors
    except Exception:
        return f'<span foreground="{text_hex}">{escape(value)}</span>'
    parts = []
    for role, piece in shell_colors.tokens(value):
        if role == "ws":
            parts.append(escape(piece))
        else:
            colour = shell_colors.HEX_BY_ROLE[role]
            bold = ' weight="bold"' if role == "program" else ""
            parts.append(f'<span foreground="{colour}"{bold}>{escape(piece)}</span>')
    return "".join(parts)


def card_markup(text: str, label_hex: str, text_hex: str) -> str:
    """Pango markup for *text*; its visible text equals *text* exactly."""
    lines = []
    for line in text.split("\n"):
        m = _ROW.match(line)
        if not m:
            lines.append(f'<span foreground="{text_hex}">{escape(line)}</span>')
            continue
        key, gap, value = m.groups()
        label = f'<span foreground="{label_hex}" weight="bold">{escape(key)}:</span>'
        if key.strip() in _COMMAND_KEYS:
            body = _command_spans(value, text_hex)
        else:
            body = f'<span foreground="{text_hex}">{escape(value)}</span>'
        lines.append(f"{label}{escape(gap)}{body}")
    return "\n".join(lines)
