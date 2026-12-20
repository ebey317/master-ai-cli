"""Float-over settings menu: rows of values you cycle with LEFT/RIGHT.

Pure logic, no terminal code, so it can be tested directly. The TUI draws
`render_lines()` and forwards keys to `handle_key()`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class MenuRow:
    key: str  # setting name passed to the apply callback
    label: str  # what the row says
    values: list[tuple[str, str]]  # (shown text, stored value)
    index: int = 0  # currently highlighted value

    @property
    def value(self) -> str:
        return self.values[self.index][1]

    @classmethod
    def with_current(cls, key, label, values, current):
        idx = next((i for i, (_, v) in enumerate(values) if v == current), 0)
        return cls(key, label, list(values), idx)


@dataclass
class SettingsMenu:
    title: str
    rows: list[MenuRow]
    on_apply: Callable[[dict[str, str]], object]
    row: int = 0
    closed: bool = field(default=False, init=False)

    def handle_key(self, key: str) -> None:
        """Keys: up, down, left, right, enter, escape. Left/right wrap around."""
        if self.closed or not self.rows:
            return
        r = self.rows[self.row]
        if key == "down":
            self.row = (self.row + 1) % len(self.rows)
        elif key == "up":
            self.row = (self.row - 1) % len(self.rows)
        elif key == "right":
            r.index = (r.index + 1) % len(r.values)
        elif key == "left":
            r.index = (r.index - 1) % len(r.values)
        elif key == "enter":
            self.on_apply({x.key: x.value for x in self.rows})
            self.closed = True
        elif key == "escape":
            self.closed = True

    def render_lines(self) -> list[tuple[str, str]]:
        """(style, text) lines; the current row is marked, the current value is [bracketed]."""
        out = []
        for i, r in enumerate(self.rows):
            cur = "> " if i == self.row else "  "
            vals = "  ".join(
                f"[{t}]" if j == r.index else f" {t} "
                for j, (t, _) in enumerate(r.values)
            )
            out.append(
                (
                    "class:menu.row.sel" if i == self.row else "class:menu.row",
                    f"{cur}{r.label:<12}{vals}",
                )
            )
        out.append(
            (
                "class:menu.hint",
                "  Up/Down row   Left/Right change   Enter apply   Esc cancel",
            )
        )
        return out


@dataclass
class ChoiceMenu:
    """A row-choice menu: Left/Right or Up/Down move, Enter selects, Esc stops."""

    title: str
    options: list[tuple[str, str]]  # (shown label, stored value)
    on_choice: Callable[[str], None]
    index: int = 0
    closed: bool = field(default=False, init=False)

    @property
    def rows(self) -> list[MenuRow]:
        return [
            MenuRow(str(i), label, [(label, label)])
            for i, (label, _) in enumerate(self.options)
        ]

    def handle_key(self, key: str) -> None:
        if self.closed or not self.options:
            return
        if key in ("up", "left"):
            self.index = (self.index - 1) % len(self.options)
        elif key in ("down", "right"):
            self.index = (self.index + 1) % len(self.options)
        elif key == "enter":
            self.on_choice(self.options[self.index][1])
            self.closed = True
        elif key == "escape":
            self.on_choice("stop")
            self.closed = True

    def render_lines(self) -> list[tuple[str, str]]:
        out = []
        for i, (label, _) in enumerate(self.options):
            cur = "> " if i == self.index else "  "
            out.append(
                (
                    "class:menu.row.sel" if i == self.index else "class:menu.row",
                    f"{cur}{label}",
                )
            )
        out.append(
            (
                "class:menu.hint",
                "  Left/Right choose   Enter select   Esc stop",
            )
        )
        return out


@dataclass
class OptionsMenu:
    """One command's options, each with what it does (2026-12-19, Lijah:
    "everything to have a menu like that"). Up/Down move, Enter, Right or Tab
    picks, Left or Esc closes without doing anything.

    2026-12-20 (Lijah, after looking at Hermes' palette): typing filters the
    list. A match in the command name ranks above one in the description, so
    the likely row is on top; Backspace widens it again."""

    title: str
    options: list[tuple[str, str]]  # (command, what it does)
    on_pick: Callable[[str], None]
    prefix: str = "/"  # "" for a list of values (names), "/" for commands
    index: int = 0
    closed: bool = field(default=False, init=False)
    filter: str = field(default="", init=False)

    @property
    def visible(self) -> list[tuple[str, str]]:
        """The options that match what has been typed, best match first."""
        q = self.filter.strip().lower()
        if not q:
            return list(self.options)
        ranked = []
        for order, (command, hint) in enumerate(self.options):
            name = command.lower()
            if name.startswith(q):
                rank = 0
            elif any(w.startswith(q) for w in re.split(r"[\s:/_-]+", name) if w):
                rank = 1
            elif q in name:
                rank = 2
            elif q in hint.lower():
                rank = 3
            else:
                continue
            ranked.append((rank, order, (command, hint)))
        ranked.sort(key=lambda t: (t[0], t[1]))
        return [row for _, _, row in ranked]

    @property
    def rows(self) -> list[MenuRow]:
        return [MenuRow(c, c, [(c, c)]) for c, _ in self.visible]

    def _set_filter(self, text: str) -> None:
        self.filter = text
        self.index = 0

    def handle_key(self, key: str) -> None:
        if self.closed:
            return
        shown = self.visible
        if key in ("escape", "left"):
            self.closed = True
        elif key == "backspace":
            self._set_filter(self.filter[:-1])
        elif len(key) == 1 and key.isprintable():
            self._set_filter(self.filter + key)
        elif not shown:
            return  # nothing is listed: only Esc/Left/Backspace/typing do anything
        elif key == "down":
            self.index = (self.index + 1) % len(shown)
        elif key == "up":
            self.index = (self.index - 1) % len(shown)
        elif key in ("enter", "right", "tab"):
            self.closed = True
            self.on_pick(shown[self.index][0])

    def render_lines(self) -> list[tuple[str, str]]:
        shown = self.visible
        width = max((len(c) for c, _ in shown), default=0) + 3
        out = []
        for i, (command, hint) in enumerate(shown):
            cur = "> " if i == self.index else "  "
            out.append(
                (
                    "class:menu.row.sel" if i == self.index else "class:menu.row",
                    f"{cur}{self.prefix}{command:<{width}}{hint}".rstrip(),
                )
            )
        if not shown:
            out.append(("class:menu.row", "  no match"))
        if self.filter:
            footer = f"  filter: {self.filter}   Backspace erases   Esc back"
        else:
            footer = "  Up/Down move   type to filter   Enter or Tab choose   Esc back"
        out.append(("class:menu.hint", footer))
        return out


REASONING_VALUES = [
    ("off", "off"),
    ("low", "low"),
    ("medium", "medium"),
    ("high", "high"),
    ("extra high", "max"),
    ("auto", "auto"),
]


def reasoning_menu(
    get_level: Callable[[], str], set_level: Callable[[str], str]
) -> SettingsMenu:
    row = MenuRow.with_current("reasoning", "Reasoning", REASONING_VALUES, get_level())
    return SettingsMenu(" Reasoning ", [row], lambda vals: set_level(vals["reasoning"]))
