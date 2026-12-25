"""Sensei full-screen TUI shell (v1.8).

Stationary bottom "input station":
  ┌─ ✏ label ──────────────────────────────┐
  │ 🥷  cursor lives here, text wraps      │
  │ /help · /model · /mode plan · /chats   │  (blue legend)
  │ 💭 rotating tip while idle             │
  └─────────────────────────────────────────┘

Everything else — AI replies, status line, scrollable history — overlays /
moves above this fixed box. The input area never shifts, so the cursor is
ALWAYS right after the ninja.

Slash-command namespace (v1.9):
  / = open the command palette
  /<name> = execute a built-in command
  All commands live under one prefix. No punctuation buckets.

Public API (used by master_ai.py):
    app = SenseiApp()
    app.set_label("thread-name")
    app.set_status("MODE:AUTO  and  MODEL:AUTO  and  MEM:42")
    app.write(text_with_ansi)          # append to output region
    app.run(on_submit=handler)         # blocks until user exits
    app.run_in_terminal(lambda: ...)   # suspend for classic input()
    app.scroll("up" | "down" | "top" | "bottom")
    app.exit()                         # clean shutdown
"""

from __future__ import annotations

import itertools
import math
import os
import re
import shutil
import string
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from prompt_toolkit import Application
from prompt_toolkit.application.current import get_app
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.formatted_text import ANSI, FormattedText
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.bindings.completion import generate_completions
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Layout
from prompt_toolkit.layout.containers import (
    ConditionalContainer,
    Float,
    FloatContainer,
    HSplit,
    Window,
    WindowAlign,
    to_container,
)
from prompt_toolkit.layout.controls import (
    FormattedTextControl,
)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.margins import ScrollbarMargin
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import Box, Dialog, Frame, RadioList, TextArea
from prompt_toolkit.widgets.base import Border

import sensei_selection
import slash_choices
import subagent_status
from cli_theme import CLI_THEMES, save_cli_theme

# Rounded corners on every frame and dialog: the one change that most separates
# a polished terminal app from a boxy one.
Border.TOP_LEFT, Border.TOP_RIGHT = "╭", "╮"
Border.BOTTOM_LEFT, Border.BOTTOM_RIGHT = "╰", "╯"

# One calm palette: warm coral brand accent, neutral greys, no filled rainbow.
BRAND = "#d97757"
INK = "#e6e6e6"
MUTED = "#8b8f98"
FAINT = "#4a4f5a"
GLOW = "#ffd9c7"  # the bright band of the idle-chore shimmer

# Idle chores (tidying the chat, drafting skills) show in the status bar while
# they run, with a band of light sliding across the words, the way Hermes and
# Claude Code show compaction (2026-12-24, Lijah: "there's a little bitty
# something in the foreground ... i don't know it's ran").
ACTIVITY_MIN_S = 2.5  # a chore that ends at once still shows this long
SHIMMER_BAND = 3  # characters lit at a time
SHIMMER_SPEED = 9.0  # characters per second
SHIMMER_GAP = 6  # dark characters before the band comes round again


def shimmer_fragments(text: str, t: float, base: str = BRAND, glow: str = GLOW) -> list:
    """`text` as (style, chars) runs with a SHIMMER_BAND-wide bright band whose
    place depends only on the time `t`, so each redraw moves it along."""
    chars = list(text)
    if not chars:
        return []
    cycle = len(chars) + SHIMMER_GAP
    start = int(t * SHIMMER_SPEED) % cycle - SHIMMER_BAND + 1
    out: list = []
    for i, ch in enumerate(chars):
        style = f"bold fg:{glow}" if start <= i < start + SHIMMER_BAND else f"fg:{base}"
        if out and out[-1][0] == style:
            out[-1] = (style, out[-1][1] + ch)
        else:
            out.append((style, ch))
    return out


from command_registry import COMMANDS as _REGISTRY_COMMANDS

HISTORY_FILE = str(Path.home() / ".master_ai_history")

# ── Smooth scrolling (2026-10-21) ─────────────────────────────────────────
# Elijah: scroll felt like "ticks" — every wheel notch / page key teleported
# the viewport in one instant repaint. Industry-standard for cell-grid TUIs
# (Neovim scroll smoothing, kitty, Claude Code's pane UX): user input updates
# a TARGET offset, an animator glides the VISIBLE offset toward it at ~60fps
# with time-constant easing, self-stopping the frame loop the moment it
# converges — zero CPU while idle. `_eased_scroll_step` is pure so tests can
# verify convergence/no-stall/clamp without building the TUI.
SCROLL_FPS = 60.0
SCROLL_TAU = 0.05  # seconds — time constant of the glide (~3.5 frames to 50%)

# 2026-10-22: bounded chat buffer. _output_chunks is append-only; the
# renderer joins the WHOLE list on every version bump and prompt_toolkit
# re-splits the full text on every paint — a single idle TUI sat at 1.2GB+
# anonymous heap overnight (py-spy caught MainThread in split_lines on the
# full buffer; arena fragmentation keeps freed space mapped forever).
# Cap: keep the newest ~3MB of chat, trim oldest-first with one marker.
_OUTPUT_BUFFER_CAP_BYTES = 4_000_000
_OUTPUT_BUFFER_TRIM_TO = 3_000_000
_OUTPUT_BUFFER_MARKER = "\n[older output trimmed — buffer capped to keep memory flat]\n"


def _friendly_chat_id(chat_id: str) -> str:
    """A raw epoch like 1797016192 means nothing on screen; show when the
    chat started instead. Non-epoch ids (names, short ids) pass through."""
    if chat_id.isdigit() and len(chat_id) == 10:
        try:
            return time.strftime("%b %-d, %-I:%M %p", time.localtime(int(chat_id)))
        except (ValueError, OverflowError, OSError):
            pass
    return chat_id


def _eased_scroll_step(
    disp: float,
    target: float,
    dt: float,
    tau: float = SCROLL_TAU,
    min_step: float = 0.5,
    snap: float = 0.75,
) -> float:
    """Advance a float scroll position toward *target* for one frame.

    Exponential approach (frame-rate independent via dt), with two guards:
    - never stalls: if a frame's eased step is smaller than *min_step* but the
      remaining distance is still ≥ 1 line, take min_step instead;
    - snaps shut: within *snap* lines of target, land exactly (renders final
      frame immediately instead of creeping).

    Returns the new position (negative result clamped to 0 — the offset can
    never go above the bottom of the buffer; overscroll upward is clamped by
    the renderer, same as before).
    """
    dt = max(0.0, min(dt, 0.1))  # clamp hiccups; a paused thread ≠ a leap
    delta = target - disp
    if delta == 0:
        return disp
    if abs(delta) <= snap:
        return max(0.0, target)
    step = delta * (1.0 - math.exp(-dt / max(1e-6, tau)))
    if abs(step) < min_step:
        step = math.copysign(min_step, delta)
    disp += step
    return max(0.0, disp)


COMMAND_MENU_HINTS = {r[0]: r[1] for r in _REGISTRY_COMMANDS if r[1]}

# Single slash-command namespace. Every built-in command is reachable via
# /<name>. The slash palette opens with just "/" and filters as you type.
# Payload commands (the ones that need an argument) keep a trailing space or
# colon so the cursor lands ready for input.
PAYLOAD_COMMANDS = {r[0] for r in _REGISTRY_COMMANDS if r[2]}

COMMAND_MENU_GROUPS = {"/": [r[0] for r in _REGISTRY_COMMANDS]}

# 2026-12-19 (Lijah): one command with several options ("mode plan",
# "mode review", "reason max:" ...) shows once in the slash list; choosing
# it opens a small menu of its options, each with what it does, like
# /reasoning. /model keeps its own provider picker.
_OPTION_MENU_SKIP = {"model"}


def _build_option_groups(commands: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for command in commands:
        base = command.split()[0].rstrip(":")
        groups.setdefault(base, []).append(command)
    return {
        base: sorted(members, key=lambda c: (c != base, c.lower()))
        for base, members in groups.items()
        if len(members) > 1 and base not in _OPTION_MENU_SKIP
    }


COMMAND_OPTION_GROUPS = _build_option_groups(COMMAND_MENU_GROUPS["/"])


def _option_menu_hint(base: str) -> str:
    own = COMMAND_MENU_HINTS.get(base, "")
    n = len(COMMAND_OPTION_GROUPS.get(base, []))
    return f"{own}  ({n} options)" if own else f"{n} options"


COMPLETER_WORDS: list[str] = []
for _group in COMMAND_MENU_GROUPS.values():
    for _cmd in _group:
        if _cmd not in COMPLETER_WORDS:
            COMPLETER_WORDS.append(_cmd)
# 2026-09-14: Elijah — "I need my slash command to be alphabetically
# aesthetic." Source stays grouped by category above (easier to maintain),
# but the palette itself sorts case-insensitively so it's scannable/
# predictable by voice/controller instead of following curation order.
COMPLETER_WORDS.sort(key=str.lower)


# Any command that legitimately needs an argument before it can run is a
# payload command; selecting it from the slash palette leaves the cursor at
# the end ready for typing instead of submitting immediately.
def _is_payload_command(command: str) -> bool:
    if command in PAYLOAD_COMMANDS:
        return True
    if command.endswith(":"):
        return True
    # subcommands that are known to need an argument
    return command in (
        "task add",
        "task done",
        "agents run",
        "agents inspect",
        "hooks enable",
        "hooks disable",
        "git commit",
        "image status",
        "search",
        "read",
        "dl",
        "mesh ask",
    )


def tab_accept_text(command: str) -> tuple[str, bool]:
    """(input text, open the next level?) after Tab accepts a slash-popup choice.
    The slash stays, so the popup keeps working; a command with options, or one
    that wants a typed value, gets a trailing space so its next level opens."""
    base = command.strip()
    if base.endswith(":"):
        return "/" + base, False  # "remember:" waits right at the colon
    if base in COMMAND_OPTION_GROUPS:
        return "/" + base + " ", True
    if _is_payload_command(base):
        return "/" + base + " ", False
    return "/" + base, False


def _menu_prefix(text: str) -> str | None:
    text = text or ""
    return text[:1] if text[:1] in COMMAND_MENU_GROUPS else None


def _menu_command_matches(text: str) -> list[str]:
    prefix = _menu_prefix(text)
    if not prefix:
        return []
    query = text[1:].strip().lower()
    # 2026-09-24: COMPLETER_WORDS below was already built specifically to be
    # alphabetized (2026-09-14 note: "I need my slash command to be
    # alphabetically aesthetic") -- but this function, which actually feeds
    # the live '/' completion popup, was reading straight from
    # COMMAND_MENU_GROUPS in its raw category-curated order and never used
    # it. The sorted list existed the whole time; nothing pointed at it.
    # Elijah caught this live: "my slash commands are still not
    # alphabetized" after two other, different lists had already been
    # fixed. Sort here at the point of use instead of trusting a second,
    # disconnected list to stay in sync with this one.
    commands = sorted(COMMAND_MENU_GROUPS.get(prefix, []), key=str.lower)
    raw_query = text[1:].lower()
    query = (query or "").strip().lower()
    if not query:
        return _collapse_option_groups(list(commands), raw_query)

    ranked = []
    for idx, command in enumerate(commands):
        cmd = command.lower()
        hint = COMMAND_MENU_HINTS.get(command, "").lower()
        cmd_words = re.split(r"[\s:/-]+", cmd)
        hint_words = re.split(r"[\s:/-]+", hint)
        if cmd.startswith(query):
            score = 0
        elif any(w.startswith(query) for w in cmd_words if w):
            score = 1
        elif any(w.startswith(query) for w in hint_words if w):
            score = 2
        elif query in cmd:
            score = 3
        elif query in hint:
            score = 4
        else:
            continue
        ranked.append((score, idx, command))
    return _collapse_option_groups(
        [command for _, _, command in sorted(ranked)], raw_query
    )


def _collapse_option_groups(commands: list[str], raw_query: str) -> list[str]:
    """Show a command with several options once, as its base word. Once the
    user has typed the base word and a space ("/mode "), its full options
    show, so typing a command out still works."""
    typed_base = raw_query.split(" ", 1)[0].rstrip(":") if " " in raw_query else None
    out: list[str] = []
    seen: set[str] = set()
    for command in commands:
        base = command.split()[0].rstrip(":")
        if base in COMMAND_OPTION_GROUPS and base != typed_base:
            if base not in seen:
                seen.add(base)
                out.append(base)
        else:
            out.append(command)
    return out


class SlashCommandCompleter(Completer):
    """Popup command palette triggered by the single '/' prefix.

    Typing '/' opens the palette. Typing after the slash filters commands by
    text or hint. The inserted text replaces the slash so the existing command
    dispatcher in master_ai.py receives the same words as manual typing.

    2026-08-30: "/model" used to be special-cased here as a type-to-filter
    live dropdown. Operator, explicitly: "I'm not typing... remove it from
    my software." /model is now intercepted before it ever reaches this
    completer (see _submit in _build_keys()) and opens a pure arrow-key
    modal picker (_open_model_picker) instead — provider list, then that
    provider's full model list, no typing at any step. This class no
    longer needs a model_catalog_fn at all; it only serves the static
    command palette now.
    """

    def get_completions(self, document, complete_event):
        # ── @file mentions (2026-12-13): typing "@" mid-message pops up
        # file and folder names, folders with a trailing '/'. Only the
        # @token completes — email addresses and @handles that aren't
        # files never match, and plain typing falls through to the slash
        # palette untouched. ──
        word = document.get_word_before_cursor(WORD=True)
        if word.startswith("@"):
            import at_mentions

            for shown in at_mentions.complete(word[1:]):
                yield Completion(
                    shown,
                    start_position=-len(word[1:]),
                    display=shown,
                )
            return
        text = document.text_before_cursor
        if "\n" in text or not _menu_prefix(text):
            return
        narrow = _term_size().columns < 100
        for command in _menu_command_matches(text):
            if narrow:
                hint = ""
            elif command in COMMAND_OPTION_GROUPS:
                hint = _option_menu_hint(command)
            else:
                hint = COMMAND_MENU_HINTS.get(command, "")
            yield Completion(
                command,
                start_position=-len(text),
                display=command,
                display_meta=hint,
            )


LEGEND_WORDS = [
    "/help",
    "/model",
    "/mode plan",
    "/chats",
    "/tts",
    "/slash",
    "e=edit label",
]

_IDLE_TIPS_RAW = [
    "type '/' for the command palette",
    "'/help' for quick reference",
    "'/mode plan' brainstorms + drafts plans (default — no execution)",
    "'/mode review' confirms every command one at a time",
    "'/mode auto' runs commands without asking — destructive still pauses",
    "'max: your prompt' runs the strongest planner/critic reasoning loop",
    "'agent: your task' runs plan → execute → critique cycles",
    "'mode connected' switches the whole session to cloud-first",
    "on a pending plan — press 1 or Enter to accept, 4 to keep talking",
    "'/copy chat' saves the full session to a markdown file",
    "'/clear cache' if Sensei is serving the same cached answer",
    "'/doctor' shows URLs, services, mode, mouse, and current task",
    "'/chats' to browse saved sessions",
    "click the chat to scroll, click the ninja to type",
    "PageUp / PageDown scroll output by a full visible page",
    "'/up' / '/down' scroll output; '/top' / '/bottom' jumps",
    "Shift+Tab cycles plan → review → auto when input is empty",
    "'/mouse remote' for phone scrolling; '/mouse local' for drag-copy",
    "'/refresh' soft-reloads the engine; '/kick' forces a supervisor respawn",
    "'/e' edits this thread's label",
    "'/model' switches the active AI model",
    "'/tts on' speaks replies out loud (Piper voice)",
    "'/remember: <fact>' saves a fact across all sessions",
    "'/' alone opens the slash palette — one prefix for everything",
]


def _idle_tip_sort_key(tip: str) -> tuple[str, str]:
    """Alphabetize by the command name the tip is actually about, not the
    raw sentence. Most tips quote the command ('/help', 'fast: ...'); pull
    the first word out of that quoted segment and use it as the primary
    key, falling back to the segment itself to break ties (e.g. the four
    'mode ...' tips) and keep the order stable if a new tip is added later
    without hand-resorting the whole list -- same self-maintaining pattern
    as show_help()'s _alphabetize_rows().
    """
    quoted = re.search(r"'(.*?)'", tip)
    segment = (quoted.group(1) if quoted else tip).lstrip("/").strip().lower()
    word = re.match(r"[a-z0-9]+", segment)
    return (word.group(0) if word else "", segment)


IDLE_TIPS = sorted(_IDLE_TIPS_RAW, key=_idle_tip_sort_key)


def ctrl_c_action(
    thinking: bool, selected: bool, typed: bool, armed_at: float, now: float
) -> str:
    """What one Ctrl+C press does: 'interrupt' | 'copy' | 'clear' | 'arm' | 'exit'.
    Quitting takes two presses within 2 seconds on an empty box."""
    if thinking:
        return "interrupt"
    if selected:
        return "copy"
    if typed:
        return "clear"
    return "exit" if 0 < now - armed_at <= 2.0 else "arm"


def _copy_to_clipboard(text: str) -> bool:
    """Put text on the desktop clipboard (X11 or Wayland). True on success."""
    import subprocess

    for cmd in (
        ["xclip", "-selection", "clipboard"],
        ["wl-copy"],
        ["xsel", "-b", "-i"],
    ):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), timeout=3, check=True)
                return True
            except Exception:
                continue
    return False


# Live reply preview (2026-12-19). Directive lines are machine instructions
# that the normal reply renderer turns into tool lines, so they are hidden
# while the model is still typing; so is a half-typed line that could still
# become one, and everything after native tool-call XML or a CREATE body.
_STREAM_DIRECTIVE_RE = re.compile(
    r"^\s*(?:RUN|RUNTERM|READ|CREATE|EDIT|SEARCH|MCP_CALL|SUBAGENT|REMEMBER|"
    r"DONE|PLAN|TODO|ASK|SKILL|BROWSER_[A-Z_]+)\s*:",
    re.IGNORECASE,
)
_STREAM_CUT_RE = re.compile(r"<tool_call|<function=|<<<(?:CONTENT|FIND|REPLACE)", re.I)


def stream_preview_text(raw: str) -> str:
    """What the live tail shows for the reply typed so far."""
    text = raw or ""
    cut = _STREAM_CUT_RE.search(text)
    if cut:
        text = text[: cut.start()]
    lines = text.split("\n")
    if lines and re.fullmatch(r"\s*[A-Za-z_]{1,14}", lines[-1]):
        lines = lines[:-1]  # may still turn into "RUN:" etc.
    kept = [ln for ln in lines if not _STREAM_DIRECTIVE_RE.match(ln)]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return out


def _term_size():
    return shutil.get_terminal_size((80, 24))


def _fit_text(text: str, width: int) -> str:
    """Clamp one-line chrome text so frame titles/status never spill.

    Measures visual terminal columns via get_cwidth, not len(): emoji and
    other wide glyphs render as 2 columns but count as 1 codepoint, so a
    len()-based clamp under-measures any title with an emoji in it (every
    frame in this UI) and the border drawn around the returned text lands
    misaligned with what's actually on screen.
    """
    text = str(text or "").replace("\n", " ")
    width = max(1, int(width or 1))
    total = sum(get_cwidth(ch) for ch in text)
    if total <= width:
        return text

    def _clip(budget):
        out, w = "", 0
        for ch in text:
            cw = get_cwidth(ch)
            if w + cw > budget:
                break
            out += ch
            w += cw
        return out

    if width <= 3:
        return _clip(width)
    return _clip(width - 3).rstrip() + "..."


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


YOU_ICON = "🗣️"  # the talking face, Lijah's pick for "you" (2026-12-12 mockup 4)
_YOU_BAND = "\x1b[48;5;236m"  # soft shaded band, like Claude Code's prompt row
_YOU_TEXT = "\x1b[1;38;5;255m"


def you_line(text: str, width: int) -> str:
    """The user's prompt as it appears in the thread: the talking face in the
    logo column, bold text, on a soft band that spans the panel. A long prompt
    wraps with every extra line under the first line's text, band included.
    Every line is at most `width` columns, so the TUI never re-wraps it."""
    import glyphs

    body = glyphs.tag(
        YOU_ICON, f"{_YOU_TEXT}{text}", indent=glyphs.INDENT, width=width - 1
    )
    out = []
    for ln in body.split("\n"):
        vis = get_cwidth(_ANSI_ESCAPE_RE.sub("", ln))
        # any reset inside the line would end the band; re-open it
        ln = ln.replace("\x1b[0m", "\x1b[0m" + _YOU_BAND + _YOU_TEXT)
        out.append(f"{_YOU_BAND}{_YOU_TEXT}{ln}{' ' * max(width - 1 - vis, 0)}\x1b[0m")
    return "\n".join(out)


def _ansi_word_wrap(text: str, width: int) -> str:
    """Re-flow `text` to `width` visible columns at word boundaries.

    prompt_toolkit's own `wrap_lines=True` (used on the chat Window) is a
    dumb character-column wrap, not a word-wrap -- confirmed straight from
    its docstring ("wrap lines" vs. scroll) and from `ANSI.__init__`'s own
    parser, which explodes plain text into one (style, char) fragment per
    character with no word-boundary tracking at all. Feeding it long model
    prose produced exactly what that implies: words split mid-syllable
    with no hyphen ("test suite" -> "test sui" / "te") the moment a
    sentence ran past the pane width. That's a real prompt_toolkit
    behavior, not a bug on our end, so the fix lives here instead: wrap
    *before* the text reaches ANSI()/the Window, so its column-wrap never
    has to fire on an unbroken run.

    ANSI escape codes are zero-width and never touched or counted toward
    the column budget -- only plain characters advance `col`. An existing
    '\\n' in the source is a hard paragraph break and is never re-flowed
    across. A single token longer than `width` (rare) hard-breaks like
    prompt_toolkit's own fallback would, rather than overflowing the line.
    """
    if width < 10:
        return text
    # 2026-12-12: wrap each source line on its own, and start its extra lines
    # under that line's text (keeping a reply's ┊ gutter), never at column 0.
    # Before this, a line a few columns too wide zigzagged back to the edge.
    return "\n".join(_wrap_one_line(src, width) for src in text.split("\n"))


_HANG_RE = re.compile(r"^( *)(?:([^\x00-\x7f])\ufe0f?( +))?")


def _hang_for(line: str) -> str:
    """Indent for a wrapped line's continuation: its leading spaces, plus the
    icon/gutter cell and gap if it starts with one (gutter bars are repeated,
    other icons become spaces)."""
    plain = _ANSI_ESCAPE_RE.sub("", line)
    m = _HANG_RE.match(plain)
    if m is None:
        return ""
    hang = m.group(1)
    if m.group(2) and m.group(3):
        icon = m.group(2)
        if icon in "┊│▎":
            hang += icon + m.group(3)
        else:
            hang += " " * (get_cwidth(icon) + len(m.group(3)))
    return hang


def _wrap_one_line(text: str, width: int) -> str:
    hang = _hang_for(text)
    if get_cwidth(hang) >= width // 2:
        hang = ""
    hang_cols = get_cwidth(hang)
    lines: list[str] = []
    line: list[str] = []  # tokens: either one visible char or one escape code
    col = 0
    last_space_tok_idx: int | None = None  # index into `line` of last plain space
    last_space_col: int = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            m = _ANSI_ESCAPE_RE.match(text, i)
            if m:
                line.append(m.group(0))
                i = m.end()
                continue
        if col >= width:
            if last_space_tok_idx is not None and last_space_col > hang_cols:
                carry = line[last_space_tok_idx + 1 :]
                lines.append("".join(line[:last_space_tok_idx]))
                line = list(hang) + carry
                col = hang_cols + (col - last_space_col - 1)
            else:
                lines.append("".join(line))
                line, col = list(hang), hang_cols
            last_space_tok_idx, last_space_col = None, 0
        if ch == " " and col > hang_cols:
            last_space_tok_idx, last_space_col = len(line), col
        line.append(ch)
        col += get_cwidth(ch)
        i += 1
    lines.append("".join(line))
    return "\n".join(lines)


class _TUIStdout:
    """Replacement for sys.stdout that writes to the TUI's output buffer.
    Every write is defensively try/excepted — a raise from here would take
    down the worker thread and silently exit the app."""

    def __init__(self, app: SenseiApp, original):
        self._app = app
        self._original = original
        self._buf = ""

    def write(self, s):
        try:
            if not s:
                return 0
            self._buf += s
            if "\n" in self._buf or len(self._buf) >= 256:
                self._app.write(self._buf)
                self._buf = ""
            return len(s)
        except Exception:
            try:
                self._original.write(s)
            except Exception:
                pass
            return len(s) if s else 0

    def flush(self):
        try:
            if self._buf:
                self._app.write(self._buf)
                self._buf = ""
        except Exception:
            pass

    def isatty(self):
        return True

    def fileno(self):
        try:
            return self._original.fileno()
        except Exception:
            return -1


def _drop_stale_line_heights(content: Any) -> None:
    """prompt_toolkit keys each wrapped-line height by the redraw counter, so an
    entry from an earlier redraw can never be used again. A layout object that is
    reused across redraws (below) must shed them, or the table gains one entry per
    chat line on every frame: this grew Sensei to 10-11 GB over a few days
    (~/.master_ai_memprobe.jsonl, prompt_toolkit/layout/controls.py:197)."""
    try:
        cache = content._line_heights_cache
        now = get_app().render_counter
        stale = [k for k in cache if k[0] != now]
        for k in stale:
            del cache[k]
    except Exception:
        pass


class SafeFormattedTextControl(FormattedTextControl):
    """FormattedTextControl that never throws IndexError from get_line.

    Reason: prompt_toolkit's render loop calls get_line(i) where i can
    come from the cursor position, ScrollState, or wrap calculations.
    If a background thread mutates the output text between frame-start
    and line-fetch, `fragment_lines[i]` can trip `list index out of
    range` (controls.py:413) and crash the render. We wrap the returned
    UIContent's get_line callable so out-of-range indices return an
    empty fragment list (rendered as a blank line) instead of throwing.
    The next frame will re-measure with the current content.
    """

    _last: tuple | None = None

    def create_content(self, width, height):
        # The base class re-splits the whole chat on every call, several times
        # per frame, even when nothing changed. Reuse the last result while the
        # text, width and cursor are the same: it also keeps UIContent's
        # per-line wrap heights.
        # Compare the very fragments the base class will draw (cached by
        # prompt_toolkit once per render). Unchanged text yields the same
        # tuples, so this comparison is nearly free.
        fragments = self._get_formatted_text_cached()
        cursor = self.get_cursor_position() if self.get_cursor_position else None
        if self._last is not None:
            last_fragments, last_key, content = self._last
            if last_key == (width, cursor) and last_fragments == fragments:
                self._fragments = fragments
                _drop_stale_line_heights(content)
                return content
        content = super().create_content(width, height)
        self._last = (fragments, (width, cursor), content)
        # prompt_toolkit caches UIContent between frames with the same
        # (width, height). Without this guard, every frame re-wraps the
        # previous wrapper, building a chain that blows the recursion
        # limit after ~1000 frames. Tag the wrapper so we only wrap once.
        if getattr(content.get_line, "_sensei_safe_wrapped", False):
            return content
        original_get_line = content.get_line

        def safe_get_line(i):
            try:
                return original_get_line(i)
            except IndexError:
                return []

        safe_get_line._sensei_safe_wrapped = True
        content.get_line = safe_get_line
        return content


class SenseiApp:
    _theme = CLI_THEMES["master-ai"]

    def __init__(self, model_catalog_fn=None, on_interrupt=None) -> None:
        # model_catalog_fn(query) -> [(pin_value, display, hint), ...]. Lets
        # "/model <query>" show a live picker across every provider key
        # that's actually configured (plus local Ollama) instead of the
        # ~20 static "model *" hint entries. Injected from master_ai.py
        # (keeps HTTP/caching logic there, out of this UI-only module).
        # Per Elijah 2026-08-20: "it should open up a model catalog for
        # every API key I have logged... scroll up and down and press
        # enter... just like every other CLI."
        self._model_catalog_fn = model_catalog_fn
        # 2026-08-30: on_interrupt() -> None, injected from master_ai.py.
        # Operator: "I need to be able to stop stuff." Ctrl+C used to only
        # queue "x" as if typed — the worker thread running handle() never
        # sees it until its CURRENT blocking call/loop iteration finishes
        # on its own, which is exactly the situation you're trying to
        # escape. This callback sets a shared threading.Event the worker
        # thread's loops poll between steps, so Ctrl+C actually cuts a
        # running chain short instead of silently waiting in line.
        self._on_interrupt = on_interrupt
        self._label = ""
        self._status: list = []
        # (label, started, ends_at) of a running idle chore
        self._activity: tuple | None = None
        self._chat_id = ""
        self._output_chunks: list[str] = []
        self._folds_open = False  # Ctrl+O: show full tool output
        self._output_lock = threading.Lock()
        # Output render cache keyed by a monotonic write-version.
        # prompt_toolkit calls the text getter multiple times per frame;
        # if output mutates between calls, line fetch can race and throw.
        # Re-render only when output actually changed.
        self._output_render_cache = None
        self._output_render_cache_version = -1
        self._output_render_lines = 0
        self._output_bytes = 0  # running size of _output_chunks (bounded via trim)
        self._output_version = 0
        self._stream_text = ""  # live preview of the reply being written
        self._stream_done = False
        self._tip_cycle = itertools.cycle(IDLE_TIPS)
        self._tip = next(self._tip_cycle)
        self._tip_last = time.time()
        self._tip_interval = 30.0  # rotate every 30s (was 5s)

        # Thinking-mode state: when the AI is generating, we rotate a different
        # set of narrative lines in the tip slot every 1.8s.
        self._thinking = False
        self._thinking_cycle = itertools.cycle(
            [
                "Grinding...",
                "Pushing through...",
                "In deep meditation...",
                "Leveling up...",
                "Getting to the goal...",
                "Ninja-ing...",
                "Doing what ninjas do...",
            ]
        )
        self._thinking_line = "Grinding..."
        self._thinking_last = 0.0
        self._thinking_interval = 1.8
        self._thinking_started = 0.0
        self._scroll_disp = 0.0  # animated float position (source of truth)
        self._scroll_target = 0.0  # input writes here; animator glides here
        self._scroll_anim_lock = threading.Lock()
        self._scroll_anim_thread = None
        self._scroll_anim_active = False
        self._scroll_offset = 0  # lines scrolled up from bottom
        self._chat_focused = False  # True when user clicked/activated chat pane

        # Three thought-states: IDLE (rotating hints), THINKING (AI working),
        # HANDOFF (Plan→Review transition). Handoff suppresses idle + thinking
        # so the dispatch moment isn't drowned out by other thoughts.
        # Elijah 2026-04-21: "animate the handoff plan with thoughts and turn
        # off all the other thoughts during the handoff plan. three different
        # modes for the thoughts."
        self._mode_now: Callable[[str], object] | None = None
        self._plan_pending = False
        self._handoff_active = False
        self._handoff_cycle = itertools.cycle(
            [
                "⚡ handing off to Review...",
                "🥋 → 🔴 mode flipping...",
                "plan accepted — Review taking over...",
                "executing plan step by step...",
                "🥋 Review mode active...",
            ]
        )
        self._handoff_line = "⚡ handing off to Review..."
        self._handoff_last = 0.0
        self._handoff_interval = 1.0

        self._input = TextArea(
            prompt="🥷  ",
            multiline=True,
            wrap_lines=True,
            scrollbar=False,
            # Keep the station compact enough for 70x24 terminals while
            # still growing for pasted prompts.
            height=Dimension(min=1, max=5, preferred=2),
            history=FileHistory(HISTORY_FILE),
            completer=SlashCommandCompleter(),
            complete_while_typing=True,
            focusable=True,
            focus_on_click=True,
            # User-typed text stays the terminal's default color — no blue.
            style="class:textinput",
        )

        # SafeFormattedTextControl catches IndexError inside get_line so
        # a mid-frame race (output thread appending while renderer is
        # measuring) never crashes the render loop. Last-frame content
        # simply blanks the affected line; next frame re-measures fresh.
        # 2026-08-31: chat pane is now focusable. Tab swaps focus between the
        # input station and the chat pane. When chat is focused, plain Up/Down
        # scroll the conversation; when input is focused, Up/Down still walk
        # input history so users can recall/edit prior messages.
        self._chat_focused = False
        # Mouse selection (drag / double-click word / triple-click line).
        self._sel_anchor = None
        self._sel_cursor = None
        self._sel_dragging = False
        self._sel_clicks = (0.0, None, 0)  # (time, position, count)
        self._sel_notice = ("", 0.0)
        self._output_render_text = ""
        self._output_control = SafeFormattedTextControl(
            text=self._render_output,
            focusable=True,
            show_cursor=False,
            get_cursor_position=self._get_output_cursor,
        )

        self._output_window = Window(
            content=self._output_control,
            # 2026-09-24: no height meant this Window asked prompt_toolkit
            # for its PREFERRED height, which for a FormattedTextControl is
            # the full content height -- i.e. the entire scrollback, not
            # "whatever fits above the input box." In a long-running session
            # (hours of history, exactly what happens over one real work
            # session) that preferred height keeps growing, and HSplit
            # squeezes the fixed input Frame below it until the frame's own
            # bottom border falls past the terminal's actual row count.
            # Elijah caught this live: "the input box isn't a full box,"
            # missing bottom border, and typed slash commands silently
            # failing to register -- the widget was rendering partly off
            # the visible 50-row pane. weight=1 tells HSplit this window
            # takes whatever space is LEFT after its fixed-height siblings
            # (header, status, the input frame) are sized, so it can never
            # push them out of frame no matter how long history gets.
            height=Dimension(weight=1),
            wrap_lines=True,
            always_hide_cursor=True,
            # class:chat is defined as `noinherit` in _build_style so the
            # Frame's mode-accent color does NOT bleed into chat content.
            # Elijah's rule 2026-04-21: chrome follows mode, TEXT stays on
            # stable semantic colors (blue=file/info, yellow=plan steps,
            # green=voice, red=warning, etc.) so his eye trains on meaning
            # instead of being re-tinted every mode change.
            style="class:chat",
            # display_arrows=False — ▲/▼ arrows at top+bottom of the track
            # read as a little pennant flag on screen, which distracts from
            # the chat content. Keep the track (useful scroll indicator),
            # drop the arrows. Typed `up`/`down`/`top`/`bottom` still scroll.
            right_margins=[ScrollbarMargin(display_arrows=False)],
        )

        # Route mouse-wheel events on the chat window into OUR scroll_offset.
        # Window's default handlers bump self.vertical_scroll, but our
        # rendering re-anchors to the invisible cursor each frame, so the
        # wheel would otherwise snap back every repaint. Overriding these
        # two methods keeps wheel and page-up/down on the same offset.
        def _wheel_step() -> int:
            # A flick of the wheel should travel: lines per notch grow while
            # notches keep arriving close together, and reset when they stop.
            now = time.monotonic()
            self._wheel_streak = (
                getattr(self, "_wheel_streak", 0) + 1
                if now - getattr(self, "_wheel_last", 0.0) < 0.15
                else 0
            )
            self._wheel_last = now
            return 3 * (1 + min(3, self._wheel_streak // 3))

        def _wheel_up():
            self._request_scroll(_wheel_step())
            try:
                self._app.invalidate()
            except Exception:
                pass

        def _wheel_down():
            self._request_scroll(-_wheel_step())
            try:
                self._app.invalidate()
            except Exception:
                pass

        self._output_window._scroll_up = _wheel_up
        self._output_window._scroll_down = _wheel_down
        # Framed chat region — wraps the output window in a bordered box so
        # text stays inside the frame on scroll instead of bleeding past the
        # edges. Title is mode-tinted (class:frame picks up the mode accent
        # color). 2026-04-20 per Elijah: "keep everything in frame instead
        # of bleeding out… we get that whole slideshow that comes down."
        # Clicking the chat frame moves focus to the chat pane; clicking the
        # input station returns focus there.
        self._output_frame = Frame(
            self._output_window,
            title="",
            style="class:frame.chat",
            modal=False,
        )

        # Click on the chat output window sets focus to chat pane. Only
        # claim MOUSE_UP (the click) — anything else, notably SCROLL_UP/
        # SCROLL_DOWN, must fall through to Window._mouse_handler so the
        # _scroll_up/_scroll_down overrides above still fire. Returning
        # None here unconditionally was swallowing wheel events outright.
        def _chat_mouse_handler(mouse_event):
            return self._chat_mouse(mouse_event)

        self._output_control.mouse_handler = _chat_mouse_handler

        self._status_control = FormattedTextControl(text=self._render_status)
        self._status_window = Window(
            content=self._status_control,
            height=1,
            align=WindowAlign.LEFT,
            style="class:status",
        )

        self._legend_control = FormattedTextControl(text=self._render_legend)
        self._legend_window = Window(
            content=self._legend_control,
            height=1,
            style="class:legend",
        )

        self._tip_control = FormattedTextControl(text=self._render_tip)
        self._tip_window = Window(
            content=self._tip_control,
            height=1,
            style="class:tip",
        )

        # 2026-12-24: running sub-agents, one line each, right above the input
        # box (Lijah: "there's a missing feature ... you have dots that's
        # saying you're sending agents to do stuff ... I don't have that").
        # The board was stored by set_subagents() but never drawn. It reads the
        # live board on every repaint (refresh_interval), so the spinner and
        # elapsed time move on their own, and the row is gone when none run.
        self._subagent_bar_control = FormattedTextControl(self._render_subagent_bar)
        self._subagent_bar_window = Window(
            content=self._subagent_bar_control,
            height=self._subagent_bar_height,
            style="class:subagent.bar",
        )

        # Tip/thinking slot ABOVE the ninja — rotating idle hints (💭) or
        # thinking animation (🥷  [thinking] ...) depending on state.
        # Restored 2026-04-20 per Elijah: "make sure the thoughts for
        # idle and thinking are on" — 1 row cost, real feedback benefit.
        #
        # 2026-09-25: status row (MODE/MODEL/CTX/MEM) moved here from the
        # very top of the screen (see `root` below) — Elijah, mid-session:
        # "once we start growing a thread it disappears and i don't see
        # it. i don't know when i'm getting close to compressing." The row
        # was never actually being pushed off-screen (the output window's
        # weight=1 height already guarantees every fixed-height sibling
        # stays visible, see its own comment) — the real issue was
        # attention, not rendering: a voice/controller-driven session with
        # no mouse naturally keeps eyes on the input area at the bottom,
        # not a thin line at the very top of a long-running window. Moving
        # it to sit directly above the input box puts CTX% (the thing he
        # specifically needs to see coming) right where he's already
        # looking every time he's about to type.
        #
        # 2026-10-15: add a subtle horizontal rule between the floating tip
        # and the status/input stack so the input station reads as one
        # anchored panel instead of a stack of loose rows.
        input_stack = HSplit(
            [
                ConditionalContainer(
                    self._tip_window, filter=Condition(self._show_tip_row)
                ),
                Window(height=1, char="─", style="class:sep"),
                ConditionalContainer(
                    self._subagent_bar_window,
                    filter=Condition(self._show_subagent_bar),
                ),
                self._status_window,
                self._input,
                self._legend_window,
            ]
        )

        self._frame = Frame(input_stack, title=self._render_label, style="class:frame")

        # Clicking anywhere on the input frame returns focus to input.
        # Same fix as _chat_mouse_handler above: only claim MOUSE_UP, else
        # NotImplemented, so the input buffer's own mouse handling (cursor
        # placement, its own scroll) isn't swallowed.
        def _input_mouse_handler(mouse_event):
            if mouse_event.event_type == MouseEventType.MOUSE_UP:
                self._focus_input()
                return None
            return NotImplemented

        # Attach handler to the input control so clicks on the input station
        # reliably return focus for typing.
        self._input.control.mouse_handler = _input_mouse_handler

        # Persistent "MASTER AI" header — single blue line pinned at the top
        # so the brand is always visible even when chat output scrolls.
        self._header_control = FormattedTextControl(
            text=self._render_header,
        )
        self._header_window = Window(
            content=self._header_control,
            height=1,
            align=WindowAlign.LEFT,
            style="class:header",
        )

        root = HSplit(
            [
                self._header_window,
                self._output_frame,
                self._frame,
            ]
        )
        # Modal /model picker — pure arrow-key + Enter navigation, no typing
        # at any step (see _open_model_picker). Floats full-screen above
        # everything else when active; a placeholder Window the rest of the
        # time so it costs nothing when hidden.
        self._picker_visible = False
        self._picker_radio = None  # currently-shown RadioList
        self._picker_on_select = None  # callback(value) fired on Enter
        # Float-over settings menus (settings_menu.SettingsMenu): rows you
        # change with LEFT/RIGHT. Shares the picker's float container.
        self._menu: Any = None  # SettingsMenu, ChoiceMenu or OptionsMenu
        self._menu_visible = False
        self._menu_factories: dict[
            str, Any
        ] = {}  # name -> callable returning a SettingsMenu
        self._picker_container = ConditionalContainer(
            Window(width=0, height=0),
            filter=Condition(lambda: self._picker_visible or self._menu_visible),
        )

        root = FloatContainer(
            content=root,
            floats=[
                Float(
                    xcursor=True,
                    ycursor=True,
                    content=CompletionsMenu(max_height=8, display_arrows=True),
                ),
                Float(
                    left=0,
                    top=0,
                    right=0,
                    bottom=0,
                    content=self._picker_container,
                ),
            ],
        )

        self._on_submit: Callable[[str], None] | None = None
        self.register_menu("rewind", self._rewind_menu)

        # Mode-aware palette — set_mode() rebuilds the Style with one of
        # these accent colors so the header, frame, status, and legend
        # all visually signal the current mode at a glance. Default
        # 'plan' at startup — chat-only brainstorm mode, no execution.
        self._mode = "plan"
        self._app = Application(
            layout=Layout(root, focused_element=self._input),
            key_bindings=self._build_keys(),
            full_screen=True,
            # Mouse ON by default — enables click-to-focus chat + wheel scroll.
            # Opt-out with SENSEI_MOUSE=0 when native terminal drag-select is
            # required; terminal copy still works via Shift+click in most
            # emulators when mouse reporting is active.
            mouse_support=os.environ.get("SENSEI_MOUSE", "1") != "0",
            # Tahuti's headless agent sits unwatched: redraw it far less often.
            refresh_interval=2.0 if os.environ.get("MASTER_AI_AGENT_DIR") else 0.25,
            style=self._build_style("plan"),
            # Force 24-bit truecolor so hex values like #ef4444 / #dc143c
            # render exactly instead of being quantized to the nearest of
            # 256 palette colors. Elijah 2026-04-20: "didnt render like
            # yours" — the issue was prompt_toolkit defaulting to 256
            # mode even though COLORTERM=truecolor.
            color_depth=ColorDepth.DEPTH_24_BIT,
            # Faster UI cadence so scrolling/typing feel native.
            min_redraw_interval=0.02,
            max_render_postpone_time=0.03,
        )

    # ── mode-aware theming ────────────────────────────────────
    # Accent color per mode — traffic-light scheme, dimmed so nothing
    # blares on the monitor. Header gets solid bg; frame/status/legend
    # get the color as foreground. Tip and thinking stay on their own
    # warm colors so they're always readable on any accent.
    # Dimmed down 2026-04-19 — original #c62828 was too bright on RustDesk-over-phone.
    _MODE_ACCENT = {
        # Stoplight remapped 2026-04-21 by semantic, not by old habit:
        #   Plan = full STOP (no execution ever) → RED
        #   Review = CAUTION (approve each step)  → AMBER
        #   Auto = GO (runs freely)               → GREEN
        # Plan's red is #cc0000 — the "true red without glare or tint" that
        # Elijah locked 2026-04-20 after the full tuning walk (#8b1a1a →
        # #b91c1c → #ef4444 → #dc2626 → #ef4444 → #dc143c → #ef4444 →
        # #c0392b → #ef4444 → #cc0000). Do NOT re-tune without his ask.
        "plan": "#9e2a2b",  # deep muted red — STOP: drafting only, no execution. Less glare than #cc0000.
        "review": "#c7761a",  # amber — CAUTION: per-command confirm, press 1/Enter to approve each
        "auto": "#1a7a3a",  # forest green — GO: runs without asking (destructive still pauses)
    }

    def _build_style(self, mode: str) -> Style:
        theme = getattr(self, "_theme", None) or CLI_THEMES["master-ai"]
        accent = theme.accent
        surface = theme.surface.lstrip("#")
        text = theme.text.lstrip("#")
        # Chrome follows the mode accent — frame borders, header, and
        # label all shift color when the mode changes. Plan=muted red,
        # Review=amber, Auto=green. The stoplight signal spans the full
        # chrome so the mode is visible at a glance, not just in status.
        return Style.from_dict(
            {
                "status": f"{MUTED}",
                "status.sep": f"{FAINT}",
                "status.mode": f"{accent} bold",
                "status.tts": "#4dd0e1 bold",
                "status.model_label": "#f48fb1 bold",
                "status.model_pinned": "#81c784 bold",
                "status.model_auto": "#bb9af7 bold",
                "status.ctx": "#ffa726 bold",
                # Running sub-agents above the input box: the same cyan the
                # status row uses for live things, so it reads as "working".
                "subagent.bar": "#4dd0e1",
                "status.mem": "#c0ca33 bold",
                "status.tasks": "#fdd835 bold",
                "status.proj": "#7aa2f7 bold",
                "status.task": "#ffab91 bold",
                "header.brand": f"{BRAND} bold",
                "header.dim": f"{FAINT}",
                "frame.chat": f"{FAINT}",
                "frame.chat frame.border": f"{FAINT}",
                "frame.chat frame.label": f"{FAINT}",
                "legend.mode": f"{accent} bold",
                "frame": f"{accent} bold",
                "frame.label": f"{accent} bold",
                "legend": f"{MUTED}",
                "legend.key": "#4dd0e1 bold",
                "legend.cmd": "#81c784 bold",
                "legend.model": "#ce93d8 bold",
                "sep": f"{FAINT}",
                "tip": f"{MUTED} italic",
                "thinking": f"{BRAND} bold",
                "textinput": f"{INK} noinherit",
                "header": f"{BRAND} bold",
                # Chat content — noinherit so the Frame's mode color doesn't
                # bleed onto text. Semantic ANSI codes from _paint_line render
                # true (blue=file/info, yellow=plan, green=voice, red=warning).
                "chat": "noinherit",
                # Scrollbar (2026-05-11) — was unset, falling to prompt_toolkit
                # defaults which render as reverse-video against the frame
                # (effectively invisible, ungrabbable). Thumb gets the mode
                # accent so the scrollbar reads as chrome and follows the
                # stoplight — Plan red / Review amber / Auto green. Track stays
                # neutral gray so the thumb has contrast. Mouse drag works when
                # SENSEI_MOUSE=1 (Elijah's remote/phone profile).
                "scrollbar": f"{FAINT} noinherit",
                "scrollbar.background": "bg:#1e2128 noinherit",
                "legend.scrolled": f"{BRAND} bold",
                "scrollbar.button": "bg:#8a5a47 #8a5a47 noinherit",
                "scrollbar.arrow": f"{accent} bold noinherit",
                # /model picker (Dialog+RadioList, _show_picker) — 2026-09-14,
                # Elijah: "solid blue screen is dull, doesn't match the brand."
                # Unstyled, this falls through to prompt_toolkit's own built-in
                # defaults: dialog=bg:#4444ff (flat blue box), dialog.body=
                # bg:#ffffff (white body), dialog frame.label=#ff0000 bold
                # (hardcoded red title that ignores mode) — none of it follows
                # the stoplight accent the rest of this app's chrome uses.
                # First pass used bare "bg:default" with no foreground, which
                # went the other way (Elijah live: "too dark, I can barely see
                # it") — "bg:default" alone leaves the foreground unset, so it
                # fell through to whatever dim default the terminal profile
                # uses instead of a color this app actually chose. Every rule
                # below now sets both an explicit dark panel fill (distinct
                # from pure terminal-default black so the dialog reads as a
                # surfaced card, not a transparent hole) and an explicit
                # light foreground, so contrast doesn't depend on the
                # terminal's own default colors.
                "dialog": f"bg:#{surface}",
                "dialog.body": f"bg:#{surface} #{text}",
                "dialog frame.label": f"{accent} bold",
                "radio": f"bg:#{surface} #{text}",
                "radio-selected": f"bg:{accent} {accent} bold",
                "radio-checked": f"{accent} bold",
                "radio-number": "#888888 bg:#1c1c1c",
            }
        )

    def set_mode(self, mode: str) -> None:
        """Swap the accent color when MODE changes. Called by master_ai.py
        on `mode plan|review|auto`. Silent no-op for unknown modes."""
        if mode not in self._MODE_ACCENT:
            return
        self._mode = mode
        try:
            self._app.style = self._build_style(mode)
            self._app.invalidate()
        except Exception:
            pass

    def set_theme(self, name: str) -> bool:
        """Switch the CLI skin, save it, and repaint the running TUI."""
        if name not in CLI_THEMES:
            return False
        if not save_cli_theme(name):
            return False
        self._theme = CLI_THEMES[name]
        try:
            self._app.style = self._build_style(getattr(self, "_mode", "auto"))
            self._app.invalidate()
        except Exception:
            pass
        return True

    # ── rendering callbacks ────────────────────────────────────

    def _show_tip_row(self):
        """Hide idle tips on small terminals so chat/input keep usable space."""
        rows = _term_size().lines
        return rows >= 28 or self._thinking or self._handoff_active

    def _render_output(self):
        """Chat output, with the mouse selection (if any) shown in reverse video."""
        rendered = self._render_output_base()
        a, b = self._sel_anchor, self._sel_cursor
        if a is None or b is None or a == b:
            return rendered
        try:
            from prompt_toolkit.formatted_text import to_formatted_text

            return sensei_selection.highlight(to_formatted_text(rendered), a, b)
        except Exception:
            return rendered

    def _render_output_base(self):
        """Return the FULL output as ANSI — scroll is handled by positioning
        an invisible cursor that Window tracks (see _get_output_cursor).

        Cache is keyed to output write-version, not time. This avoids
        reparsing the full chat history on every idle repaint while still
        keeping render snapshots consistent across line-measure calls.
        """
        with self._output_lock:
            version = self._output_version
            if (
                self._output_render_cache is not None
                and self._output_render_cache_version == version
            ):
                return self._output_render_cache
            text = "".join(self._output_chunks)
            live = self._stream_text
        import tool_trail

        text = tool_trail.apply_folds(text, self._folds_open)
        if live:
            width = max(20, _term_size().columns - 4)
            text += "\n" + _ansi_word_wrap(live, width) + "\n"
        rendered = ANSI(text)
        self._output_render_text = text
        self._output_render_cache = rendered
        self._output_render_cache_version = version
        self._output_render_lines = max(0, text.count("\n"))
        return rendered

    def _get_output_cursor(self):
        """Invisible cursor that Window auto-scrolls to keep visible.
        - scroll_offset == 0 → cursor at bottom of buffer → Window shows latest
        - scroll_offset  > 0 → cursor N lines above bottom → Window shows N back

        Uses the line count cached by _render_output so cursor y can
        never exceed what the control's fragment_lines actually contains.
        Prevents `list index out of range` in FormattedTextControl when
        output is appended between render-cycle getter calls.

        2026-10-21: cursor sits INSIDE the viewport (`- 1`) — the last
        visible row, not one past it. A cursor one row below the viewport
        bottom makes Window auto-scroll re-adjust every paint and fight the
        glide set in _apply_scroll_to_render (flicker/jank on wheel).
        """
        # Ensure cache is populated for this frame. If _render_output
        # hasn't been called yet this tick (cold start), populate now.
        self._fresh_line_count()
        total = self._output_render_lines
        offset = min(self._scroll_offset, max(0, total - 1))
        # Pin the viewport directly. Moving only the invisible cursor left the
        # first notches "dead" (the cursor just walked up through a view that
        # never moved), and Home/End/wheel then disagreed with the scrollbar.
        # Chat lines are pre-wrapped, so one line is one row here.
        info = getattr(self._output_window, "render_info", None)
        height = (info.window_height if info is not None else 0) or max(
            5, _term_size().lines - 9
        )
        top = max(0, total - height - offset)
        self._output_window.vertical_scroll = top
        y = min(max(0, total - 1), top + height - 1)
        return Point(x=0, y=y)

    def _apply_scroll_to_render(self, offset_int: int) -> None:
        """Force the output window's scroll position from the glide state.

        prompt_toolkit 3.0.52 keeps scroll state on WindowRenderInfo between
        renders, and its auto-scroll only guarantees the cursor stays
        VISIBLE — it never tracks the glide. With the invisible-cursor
        architecture that meant the first wheel notches moved the cursor
        through an unchanged viewport (dead notches) and the view then
        re-snapped only at viewport edges — the "stolen/teleporting" feel.

        Setting `info.vertical_scroll` per glide frame IS honored across
        renders (sandbox-proven on the engine's 3.0.52), so every notch
        animates immediately: viewport rows shown =
        [total - window_height - offset, total - offset).

        2026-10-22: the mutation itself now runs via call_soon_threadsafe on
        the app's own event loop instead of directly from this method's
        caller (_animate_scroll, a background daemon thread at ~60fps).
        prompt_toolkit's own render pass reads AND writes this same
        WindowRenderInfo on the main thread during its paint cycle;
        mutating it concurrently from a second thread races that, which is
        exactly the class of bug behind "scrolling feels broken/stuck" —
        Application.invalidate() already solves the identical problem this
        same way internally (loop.call_soon_threadsafe), so this mirrors
        prompt_toolkit's own proven pattern rather than inventing a new one.
        """
        app = getattr(self, "_app", None)
        loop = getattr(app, "loop", None) if app is not None else None

        def _do_apply() -> None:
            window = getattr(self, "_output_window", None)
            if window is None:
                return
            info = getattr(window, "render_info", None)
            if info is None or info.window_height is None:
                return
            total = self._output_render_lines
            if not total:
                return
            want = max(0, total - info.window_height - offset_int)
            if info.vertical_scroll != want:
                info.vertical_scroll = want

        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(_do_apply)
        else:
            _do_apply()

    def _render_status(self):
        # 2026-09-24: every field gets its OWN color instead of the whole
        # bar sharing one mode-accent color (see _build_style — Plan mode's
        # accent is literally a shade of red, so the entire status line,
        # not just one field, silently went reddish in Plan mode. Elijah:
        # "I don't want red up there" / "all of them to have different
        # colors." Each tag below maps to its own fixed "status.<tag>"
        # style, independent of mode.
        width = max(10, _term_size().columns - 2)
        fields = self._status or []
        narrow = width < 82
        sep_text = " · " if narrow else "  ·  "
        activity = self._activity_fragments()
        if activity:
            # The chore's own chip goes first and the fields below share what is
            # left, so a busy bar drops trailing fields instead of overflowing.
            width -= sum(get_cwidth(text) for _style, text in activity) + len(sep_text)

        clean_fields = []
        for field in fields:
            field_text = "".join(text for _tag, text in field)
            if narrow and field_text == "MODEL:AUTO+CLOUD":
                # Keep the actual selected model visible on narrow terminals.
                field = [("model_label", "MODEL:"), ("model_auto", "AUTO")]
            clean_fields.append(field)

        # 2026-10-22: each field renders as a padded badge/chip (a
        # leading/trailing space INSIDE the field's own colored span,
        # mirroring _pill()'s own badge padding in master_ai.py) instead of
        # colored text touching the separator directly.
        def _field_plain(field):
            return " " + "".join(text for _tag, text in field) + " "

        if not clean_fields:
            return FormattedText(
                [("class:status", " ")] + activity + [("class:status", " ")]
            )

        # 2026-10-22: used to be all-or-nothing — if the FULL bar didn't
        # fit (TASKS/PROJ/TASK are the usual culprits; they're last in
        # priority order, same order master_ai.py builds `parts` in), the
        # whole thing fell back to one plain, uncolored string and every
        # field's badge color vanished at once. Elijah, after seeing that
        # exact case live: "put my color back on there and make sure it's
        # got different colors." Fix: greedily keep fields (in their given,
        # already-priority-ordered sequence — MODE/MODEL/CTX/MEM first,
        # TASKS/PROJ/TASK last) for as long as they fit, and drop only the
        # trailing ones that don't — never discard color just because one
        # optional field made the bar too long.
        budget = width - 2
        kept: list = []
        running = 1  # leading separator space
        for i, field in enumerate(clean_fields):
            piece = (sep_text if i > 0 else "") + _field_plain(field)
            if running + len(piece) > budget and kept:
                break  # keep at least the first field even if it overflows
            running += len(piece)
            kept.append(field)
        truncated = len(kept) < len(clean_fields)

        if not kept:
            # Pathological: not even one field fits. Last-resort plain text,
            # same shape as the old all-or-nothing fallback.
            plain = sep_text.join(_field_plain(f) for f in clean_fields)
            return FormattedText([("class:status", f" {_fit_text(plain, budget)} ")])

        fragments = [("class:status.sep", " ")]
        if activity:
            fragments += activity + [("class:status.sep", sep_text.rstrip(" ") or " ")]
        for i, field in enumerate(kept):
            if i > 0:
                fragments.append(("class:status.sep", sep_text))
            # Sub-segments of the SAME field render back-to-back, no gap
            # (e.g. MODEL's ["MODEL:" label, value] pair). The padding
            # space on each end takes that end's own color, so a two-tone
            # field (MODEL's label+value) reads as one continuous chip
            # rather than the badge fill stopping short of the edges.
            first_tag, last_tag = field[0][0], field[-1][0]
            fragments.append((f"class:status.{first_tag}", " "))
            for tag, text in field:
                fragments.append((f"class:status.{tag}", text))
            fragments.append((f"class:status.{last_tag}", " "))
        if truncated:
            fragments.append(("class:status.sep", sep_text + "…"))
        fragments.append(("class:status.sep", " "))
        return FormattedText(fragments)

    def _subagent_bar_lines(self):
        width = max(40, _term_size().columns - 4)
        try:
            return subagent_status.render_bar_lines(width)
        except Exception:
            return []

    def _show_subagent_bar(self):
        return bool(self._subagent_bar_lines())

    def _subagent_bar_height(self):
        return max(1, len(self._subagent_bar_lines()))

    def _render_subagent_bar(self):
        lines = self._subagent_bar_lines()
        return FormattedText([("class:subagent.bar", "\n".join(lines))])

    def _render_subagents(self):
        # Live sub-agent board, rendered as the same fragments the TUI uses.
        # Kept as a method so the /agents panel and the status bar share one
        # source of truth with the CLI renderer in subagent_status.py.
        lines = subagent_status.render_expanded(width=120)
        if not lines:
            return FormattedText([("class:subagent.empty", "  SUBAGENTS · none\n")])
        return FormattedText(
            [(f"class:subagent.{i % 2}", line + "\n") for i, line in enumerate(lines)]
        )

    def _render_header(self):
        width = max(10, _term_size().columns)
        clock = time.strftime("%a %b %-d  %-I:%M %p")
        brand = " 🥷  Master AI"
        sub_title = "  Sensei" if width >= 50 else ""
        gap = max(1, width - get_cwidth(brand) - get_cwidth(sub_title) - len(clock) - 2)
        return FormattedText(
            [
                ("class:header.brand", brand),
                ("class:header.dim", sub_title),
                ("class:header.dim", " " * gap + clock + " "),
            ]
        )

    def _render_label(self):
        width = max(10, _term_size().columns - 6)
        chat_id = _friendly_chat_id(self._chat_id or "")
        focus = "●" if self._chat_focused else "○"
        if self._label and chat_id:
            lbl = f" ✏ {self._label} · {chat_id} {focus}"
        elif self._label:
            lbl = f" ✏ {self._label} {focus}"
        elif chat_id:
            lbl = f" {chat_id} {focus}"
        else:
            lbl = f" {focus}"
        lbl = _fit_text(lbl, min(width, 56 if width >= 100 else width))
        return FormattedText([("class:frame.label", lbl)])

    def _render_label_with_tip(self):
        """Frame title: label + rotating tip, inline with the ninja's frame.
        One line, always visible, doesn't scroll away."""
        lbl = f" ✏ {self._label} " if self._label else " ✏ "
        # Freeze rotation while user is typing
        typing = bool(self._input.text)
        if not typing:
            now = time.time()
            if now - self._tip_last >= self._tip_interval:
                self._tip = next(self._tip_cycle)
                self._tip_last = now
        return FormattedText(
            [
                ("class:frame.label", lbl),
                ("class:tip", f"  💭 {self._tip} "),
            ]
        )

    def _render_legend(self):
        note, until = self._sel_notice
        if note and time.monotonic() < until:
            return FormattedText([("class:legend.scrolled", note)])
        # Single slash-command namespace. The legend advertises the one
        # prefix that opens the command palette, plus a few core shortcuts.
        current_mode = getattr(self, "_mode", "plan").upper()
        behind = int(min(self._scroll_offset, self._max_offset()))
        if behind > 0:
            return FormattedText(
                [
                    ("class:legend.scrolled", f" ↑ scrolled back {behind} lines"),
                    (
                        "class:legend",
                        "  ·  End = back to latest  ·  PgUp/PgDn  ·  wheel",
                    ),
                ]
            )
        return FormattedText(
            [
                ("class:legend.mode", f" ⏵⏵ {current_mode.lower()} mode"),
                ("class:legend.key", "  (shift+tab to cycle)"),
                ("class:sep", "  ·  "),
                ("class:legend.cmd", "/ for commands"),
                ("class:sep", "  ·  "),
                ("class:legend.model", "/model"),
            ]
        )

    def _render_tip(self):
        """Tip line has three states:
        - typing    → empty (disappears completely)
        - thinking  → '🥷  [thinking] <rotating>' every 1.8s
        - idle      → '💭 <rotating hint>' every 30s
        """
        typing = bool(self._input.text)
        if typing:
            return FormattedText([])
        now = time.time()
        if self._thinking:
            if now - self._thinking_last >= self._thinking_interval:
                self._thinking_line = next(self._thinking_cycle)
                self._thinking_last = now
            elapsed = ""
            if self._thinking_started:
                total = max(0, int(now - self._thinking_started))
                mm, ss = divmod(total, 60)
                elapsed = f" [{mm}:{ss:02d}]"
            line = _fit_text(
                f"🥷  [thinking]{elapsed} {self._thinking_line}",
                _term_size().columns - 4,
            )
            return FormattedText(
                [
                    ("class:thinking", line),
                ]
            )
        if now - self._tip_last >= self._tip_interval:
            self._tip = next(self._tip_cycle)
            self._tip_last = now
        line = _fit_text(f"💭 {self._tip}", _term_size().columns - 4)
        return FormattedText([("class:tip", line)])

    def _active_comma_completion(self) -> str | None:
        """Return the selected punctuation-menu command, or the first match."""
        buf = self._input.buffer
        state = getattr(buf, "complete_state", None)
        if not state or not getattr(state, "completions", None):
            return self._menu_query_match(buf.document.text_before_cursor)
        original = getattr(state, "original_document", None)
        source = (
            original.text_before_cursor if original else buf.document.text_before_cursor
        )
        if "\n" in source or not _menu_prefix(source):
            return None
        index = state.complete_index if state.complete_index is not None else 0
        try:
            return state.completions[index].text
        except Exception:
            return None

    def _menu_query_match(self, text: str) -> str | None:
        """Fallback when Enter lands before prompt_toolkit opens completions."""
        if "\n" in text or not _menu_prefix(text):
            return None
        matches = _menu_command_matches(text)
        return matches[0] if matches else None

    def _open_values_menu(self, command: str, values: list) -> None:
        """Pick the name a command needs from a list instead of typing it
        (2026-12-20, Lijah: he does not want to type to choose). A command that
        needs more words after the name ("agents run <name> <task>") gets the
        name put in the box; every other pick runs."""

        import settings_menu

        def _pick(value: str) -> None:
            full = f"{command} {value}"
            if slash_choices.needs_more_text(command):
                self._input.buffer.document = Document(full + " ", len(full) + 1)
                try:
                    self._app.invalidate()
                except Exception:
                    pass
            else:
                self._run_menu_command(full)

        self._input.text = ""
        self._menu = settings_menu.OptionsMenu(
            f" /{command} ", list(values), _pick, prefix=""
        )
        self._menu_visible = True
        self._draw_menu()

    def _insert_payload_command(self, command: str) -> bool:
        """Payload commands wait for user text after the command is inserted.
        When the name they need already exists somewhere (skill drafts,
        subagents, hooks, open tasks) a pick list opens instead."""
        if not _is_payload_command(command):
            return False
        values = slash_choices.choices_for(command)
        if values:
            self._open_values_menu(command, values)
            return True
        suffix = "" if command.endswith(":") else " "
        self._input.buffer.document = Document(command + suffix, len(command + suffix))
        try:
            self._app.invalidate()
        except Exception:
            pass
        return True

    # ── key bindings ───────────────────────────────────────────

    def _build_keys(self) -> KeyBindings:
        kb = KeyBindings()

        # Modal picker (/model): app-level bindings so Enter/Escape stay
        # active for as long as self._picker_visible is True, regardless
        # of which widget technically has focus inside the picker.
        #
        # 2026-08-30: eager=True is load-bearing here — traced it: without
        # it, this handler never fires at all when the RadioList has focus.
        # prompt_toolkit resolves a key against the focused control's own
        # bindings first; RadioList already binds "enter" locally (moves
        # _selected_index into current_value), and that wins outright over
        # a non-eager app-level binding for the same key — this one simply
        # never ran. eager=True gives this handler priority instead.
        # That in turn means RadioList's own enter handler (the thing that
        # syncs current_value from _selected_index) never gets a chance to
        # run either — so don't read radio.current_value here, it can be
        # stale from construction if the user arrowed but never triggered
        # RadioList's own enter. Read the highlighted index directly.
        @kb.add("enter", filter=Condition(lambda: self._picker_visible), eager=True)
        def _picker_confirm(event):
            radio = self._picker_radio
            on_select = self._picker_on_select
            value = None
            if radio is not None:
                try:
                    value = radio.values[radio._selected_index][0]
                except Exception:
                    value = radio.current_value
            self._close_picker()
            if value is not None and on_select is not None:
                on_select(value)

        @kb.add("escape", filter=Condition(lambda: self._picker_visible), eager=True)
        @kb.add("c-c", filter=Condition(lambda: self._picker_visible), eager=True)
        def _picker_cancel(event):
            self._close_picker()

        for _k in (
            "up",
            "down",
            "left",
            "right",
            "enter",
            "tab",
            "backspace",
            "escape",
            "c-c",
        ):

            @kb.add(_k, filter=Condition(lambda: self._menu_visible), eager=True)
            def _menu_key(event, _k=_k):
                self._menu_key("escape" if _k == "c-c" else _k)

        # Typing in an open menu filters it (Hermes-style) instead of landing in
        # the input box hidden behind it.
        for _ch in string.ascii_letters + string.digits + string.punctuation + " ":

            @kb.add(_ch, filter=Condition(lambda: self._menu_visible), eager=True)
            def _menu_char(event, _ch=_ch):
                self._menu_key(_ch)

        # Tab in the slash popup: accept the highlighted command, keep the slash,
        # and open its options (or its pick list) straight away -- Hermes'
        # "accept, then show the next level". Any other text keeps the stock Tab
        # (including @file completion).
        @kb.add(
            "tab",
            filter=has_focus(self._input)
            & Condition(lambda: not self._menu_visible and not self._picker_visible),
            eager=True,
        )
        def _tab_accept(event):
            buf = event.current_buffer
            # Empty box + a suggested next prompt showing: Tab fills it in
            # (Enter then sends it) -- the same Tab-to-take Hermes offers.
            if not buf.text and buf.suggestion is not None and buf.suggestion.text:
                take = buf.suggestion.text
                buf.document = Document(take, len(take))
                return
            state = buf.complete_state
            chosen = (
                state.current_completion.text
                if state and state.current_completion is not None
                else None
            )
            if chosen is None:
                text = buf.text
                if not text.startswith("/") or "\n" in text:
                    generate_completions(event)
                    return
                matches = _menu_command_matches(text)
                if not matches:
                    return
                chosen = matches[0]
            if state:
                buf.cancel_completion()
            if slash_choices.choices_for(chosen):
                self._open_values_menu(chosen, slash_choices.choices_for(chosen))
                return
            new_text, goes_on = tab_accept_text(chosen)
            buf.document = Document(new_text, len(new_text))
            if goes_on:
                buf.start_completion(select_first=False)

        @kb.add("enter", filter=has_focus(self._input))
        def _submit(event):
            # /model (no trailing text) opens the arrow-key modal picker —
            # provider list, then that provider's full model list, no
            # typing at either step.
            #
            # 2026-08-30: re-enabled after root-causing and headlessly
            # verifying the two real bugs that made this crash/hang every
            # time: (1) ConditionalContainer.content only runs to_container()
            # inside __init__, not on later reassignment — assigning a
            # Dialog directly (a widget wrapper, not itself a Container)
            # blew up on the next screen draw with 'Dialog' object has no
            # attribute 'write_to_screen', which prompt_toolkit's own
            # asyncio exception handler turned into the "Press ENTER to
            # continue..." loop. Fixed with to_container() in _show_picker.
            # (2) the app-level Enter handler for the picker never fired at
            # all when the RadioList had focus — RadioList's own local
            # "enter" binding won by default; needed eager=True. Verified
            # end-to-end headlessly: provider list -> arrow down -> Enter
            # -> model list -> Enter -> correct dispatch, and Escape
            # cancels cleanly.
            _bare = self._input.text.strip().lower()
            if _bare.lstrip("/") in self._menu_factories:
                self._record_history_entry(self._input.text)
                self._input.text = ""
                self.open_menu(_bare.lstrip("/"))
                return
            if _bare in ("/model", "model"):
                self._record_history_entry(self._input.text)
                self._input.text = ""
                self._open_model_picker()
                return
            if (
                _bare.lstrip("/") in COMMAND_OPTION_GROUPS
                and _bare.lstrip("/") not in self._menu_factories
            ):
                self._input.buffer.cancel_completion()
                self._record_history_entry(self._input.text)
                self._input.text = ""
                self._open_options_menu(_bare.lstrip("/"))
                return

            _typed_values = slash_choices.choices_for(_bare)
            if _typed_values:
                # "/hooks enable" typed out with no name: pick it, don't type it.
                self._input.buffer.cancel_completion()
                self._record_history_entry(self._input.text)
                self._open_values_menu(_bare.lstrip("/"), _typed_values)
                return

            menu_command = self._active_comma_completion()
            if menu_command:
                # Reached via the completion dropdown (arrow/Tab to
                # highlight "model", then Enter) instead of typing the full
                # word out — must not fall through to normal dispatch, or
                # this bypasses the picker exactly like the bare-text path
                # above does.
                if menu_command.strip().lower() == "model":
                    self._input.buffer.cancel_completion()
                    self._record_history_entry(self._input.text)
                    self._input.text = ""
                    self._open_model_picker()
                    return
                if menu_command in self._menu_factories:
                    self._input.buffer.cancel_completion()
                    self._input.text = ""
                    self.open_menu(menu_command)
                    return
                if menu_command in COMMAND_OPTION_GROUPS:
                    self._input.buffer.cancel_completion()
                    self._input.text = ""
                    self._open_options_menu(menu_command)
                    return
                self._input.buffer.cancel_completion()
                if self._insert_payload_command(menu_command):
                    return
                text = menu_command
                self._record_history_entry(text)
                self._input.text = ""
                self._scroll_offset = 0
                self.write(
                    "\n" + you_line(text, max(20, _term_size().columns - 4)) + "\n"
                )
                if self._on_submit:
                    t = threading.Thread(
                        target=self._safe_dispatch,
                        args=(text,),
                        daemon=True,
                    )
                    t.start()
                return

            # Multi-line paste fix (2026-04-24): pasted text contains \n
            # characters that arrive as rapid-fire Enter events. Real
            # human Enters are always >50ms apart. If this Enter is within
            # 50ms of the previous one, it's part of a paste — insert as
            # newline instead of submitting. Without this, pasted prompts
            # get chopped into per-line submissions and Plan mode never
            # sees the full request (the slideshow-prompt-fragmented bug).
            import time as _t

            _now = _t.monotonic()
            _last = getattr(self, "_last_enter_time", 0.0)
            self._last_enter_time = _now
            if (_now - _last) < 0.05:
                self._input.buffer.insert_text("\n")
                return
            text = self._input.text.rstrip("\n")
            self._record_history_entry(text)
            self._input.text = ""
            self._scroll_offset = 0
            # Echo the user's message into the chat scrollback so they can
            # scroll up later and reference what they asked.
            if text:
                self.write(
                    "\n" + you_line(text, max(20, _term_size().columns - 4)) + "\n"
                )
            if self._on_submit:
                # run handler in worker so the app keeps repainting
                t = threading.Thread(
                    target=self._safe_dispatch,
                    args=(text,),
                    daemon=True,
                )
                t.start()

        @kb.add("escape", "enter", filter=has_focus(self._input))
        def _newline(event):
            self._input.buffer.insert_text("\n")

        @kb.add("down", filter=has_focus(self._input))
        def _completion_down(event):
            if self._active_comma_completion():
                self._input.buffer.complete_next()
            else:
                event.current_buffer.history_forward()

        @kb.add("up", filter=has_focus(self._input))
        def _completion_up(event):
            if self._active_comma_completion():
                self._input.buffer.complete_previous()
            else:
                event.current_buffer.history_backward()

        # Global Up/Down handling: scroll chat one line — ONLY when chat is
        # focused. 2026-09-01: this used to be unconditional (filter=True,
        # no-op internally unless _chat_focused), which looked harmless but
        # wasn't: an unconditional "down"/"up" binding matches even while
        # input is focused with the completion menu open, and it won the
        # resolution over _completion_down/_completion_up above (both
        # filtered to has_focus(self._input)) - so THOSE never fired.
        # Reproduced live with real piped keystrokes: typing "/m" then
        # pressing Down left complete_index at None every time - the
        # completion menu never actually navigated, and Up/Down history
        # recall was silently broken the same way. Elijah: "if i press m,
        # anything that starts with m presses up... it's not correct."
        # Filtering these to chat-focus-only lets the input-focused
        # bindings above own Down/Up again, and these still own chat
        # scrolling exactly like before.
        @kb.add("down", filter=Condition(lambda: self._chat_focused))
        def _global_down(event):
            self._request_scroll(-1)
            event.app.invalidate()

        @kb.add("up", filter=Condition(lambda: self._chat_focused))
        def _global_up(event):
            self._request_scroll(1)
            event.app.invalidate()

        @kb.add("c-c")
        def _sigint(event):
            # 2026-08-30: while something is actively running (self._thinking
            # True — a real turn is in flight in the worker thread), Ctrl+C
            # sets the shared interrupt signal directly instead of queueing
            # "x" as text. Queued text only gets read once the CURRENT
            # blocking call/loop iteration finishes on its own — no help at
            # all for cutting a stuck or slow chain short, which is exactly
            # when Ctrl+C actually gets reached for. Idle behavior (queue
            # "x" as exit, or app.exit()) is unchanged.
            if self._thinking and self._on_interrupt:
                try:
                    self._on_interrupt()
                except Exception:
                    pass
                self.write(
                    "\n\033[33m  ⏹ Interrupt requested — stopping after the current step...\033[0m\n"
                )
                return
            # 2026-12-12: Lijah — "control c for me doesn't work in my agent of
            # empires." Idle Ctrl+C used to send "x" straight away: Sensei
            # saved and quit with the deliberate-quit code, so the supervisor
            # did not bring it back. Now it works like Claude Code:
            #   selected text in the box -> copy it to the clipboard
            #   text in the box          -> clear the box
            #   empty box                -> "press Ctrl+C again to exit";
            #                               only a second press within 2s quits
            buf = self._input.buffer
            sel = buf.document.selection_range() if buf.selection_state else None
            now = time.monotonic()
            action = ctrl_c_action(
                False,
                bool(sel and sel[1] > sel[0]),
                bool(buf.text),
                getattr(self, "_ctrl_c_armed_at", 0.0),
                now,
            )
            if action == "copy" and sel:
                text = buf.text[sel[0] : sel[1]]
                buf.exit_selection()
                if _copy_to_clipboard(text):
                    self.write("\n\033[38;5;245m      📋  copied to clipboard\033[0m\n")
                return
            if action == "clear":
                buf.reset()
                self._ctrl_c_armed_at = 0.0
                return
            if action == "arm":
                self._ctrl_c_armed_at = now
                self.write(
                    "\n\033[38;5;245m      ⏻  press Ctrl+C again to exit Sensei\033[0m\n"
                )
                return
            self._ctrl_c_armed_at = 0.0
            if self._on_submit:
                threading.Thread(
                    target=self._safe_dispatch,
                    args=("x",),
                    daemon=True,
                ).start()
            else:
                event.app.exit()

        # Bracketed paste — PROPER fix for multi-line paste-split bug
        # (2026-04-24). When the terminal sends bracketed-paste sequences
        # (ESC[200~ ... ESC[201~), prompt_toolkit fires a single
        # Keys.BracketedPaste event with the full pasted text in
        # event.data. Insert it directly into the buffer — newlines stay
        # as text characters, NOT as separate Enter key events. This
        # supersedes the time-heuristic in _submit which only catches
        # consecutive newlines but misses the first one in any burst.
        # The slideshow-prompt-split bug Elijah hit — this is the cure.
        @kb.add(Keys.BracketedPaste)
        def _paste(event):
            event.current_buffer.insert_text(event.data)

        @kb.add("s-tab", filter=has_focus(self._input))
        def _shift_tab(event):
            """Shift+Tab cycles ONLY plan → review → auto → plan.

            Matches Claude Code's 3-state Shift-Tab toggle. Universal CLI
            convention: Shift+Tab is the mode/agency-level switch, not a
            generic settings menu.

            - Completion menu open → step backward through choices (terminal
              standard reverse-tab behavior).
            - Input empty or has text → cycle mode. Shift+Tab is the
              mode/agency-level switch, not a generic completion key;
              starting completion on a half-typed prompt would leave the
              user in whatever mode they were already in.
            - Cycle mode: type the next `mode <name>` command
              and submit it. The existing command parser in master_ai.py
              handles save_mode() + _SENSEI_APP.set_mode() + chrome repaint,
              so we don't duplicate that logic here.
            """
            buf = self._input.buffer
            state = getattr(buf, "complete_state", None)
            if state and getattr(state, "completions", None):
                buf.complete_previous()
                return
            self._cycle_mode()

        # Single scroll binding — Shift+Up / Shift+Down. Elijah's pick
        # 2026-04-19: "only want one" + "hold is scroll." Shift is a real
        # modifier, so terminal key-repeat fires continuous Shift+Up
        # events while held → smooth scroll. Tap = one event = 3 lines.
        # Plain Up/Down stay reserved for input history when input is focused,
        # and for chat scrolling when the chat pane is focused.
        @kb.add("s-up", filter=Condition(lambda: not self._chat_focused))
        @kb.add("pageup", filter=Condition(lambda: not self._chat_focused))
        def _scroll_up_shift(event):
            self._request_scroll(max(8, _term_size().lines - 8))
            event.app.invalidate()

        @kb.add("s-down", filter=Condition(lambda: not self._chat_focused))
        @kb.add("pagedown", filter=Condition(lambda: not self._chat_focused))
        def _scroll_down_shift(event):
            self._request_scroll(-max(8, _term_size().lines - 8))
            event.app.invalidate()

        # Chat-pane focus, plain Up/Down: owned by the global _global_up/
        # _global_down bindings below (they no-op unless chat is focused) -
        # do NOT also bind "up"/"down" here, that double-fires both
        # handlers per keypress (2 lines scrolled instead of 1).
        @kb.add("pageup", filter=Condition(lambda: self._chat_focused))
        def _chat_page_up(event):
            self._request_scroll(max(8, _term_size().lines - 8))
            event.app.invalidate()

        @kb.add("pagedown", filter=Condition(lambda: self._chat_focused))
        def _chat_page_down(event):
            self._request_scroll(-max(8, _term_size().lines - 8))
            event.app.invalidate()

        @kb.add("home", filter=Condition(lambda: self._chat_focused))
        def _chat_scroll_top(event):
            # 10000 = "far enough to hit the top" (render clamps at 0). Eased
            # glide to the top beats the old teleport.
            self._scroll_to(10_000)
            event.app.invalidate()

        @kb.add("end", filter=Condition(lambda: self._chat_focused))
        def _chat_scroll_bottom(event):
            self._scroll_to(0)
            event.app.invalidate()

        # From the input box: Ctrl+Home / Ctrl+End always jump, and plain
        # Home / End jump when nothing is typed (otherwise they move the cursor).
        @kb.add("c-o")
        def _toggle_folds(event):
            """Ctrl+O: show / hide the full output of every tool call."""
            with self._output_lock:
                self._folds_open = not self._folds_open
                self._output_version += 1
            event.app.invalidate()

        @kb.add("c-home")
        @kb.add(
            "home",
            filter=Condition(lambda: not self._chat_focused and not self._input.text),
        )
        def _input_scroll_top(event):
            self._scroll_to(10_000)
            event.app.invalidate()

        @kb.add("c-end")
        @kb.add(
            "end",
            filter=Condition(lambda: not self._chat_focused and not self._input.text),
        )
        def _input_scroll_bottom(event):
            self._scroll_to(0)
            event.app.invalidate()

        # Clicking the input frame or pressing Escape returns focus to input.
        @kb.add("escape")
        def _focus_input_escape(event):
            if self._chat_focused:
                self._focus_input()
            # Otherwise let prompt_toolkit handle the default Escape behavior.

        return kb

    # ── helpers ────────────────────────────────────────────────

    @property
    def _scroll_offset(self) -> int:
        """Lines the viewport sits above the bottom of the buffer.

        Read what the renderer/scrollbar read (unchanged contract). Backed by
        the float `_scroll_disp` the animator glides; rounds to an int for the
        cursor math. Writes snap BOTH the float and `_scroll_target` — used by
        text-arrival follow (write(), new lines keep the viewport pinned) and
        instant snags (clear_output, submit), NOT by user scroll inputs, which
        go through _request_scroll()/_scroll_to() so the glide can animate.
        """
        return int(round(self._scroll_disp))

    @_scroll_offset.setter
    def _scroll_offset(self, v) -> None:
        with self._scroll_anim_lock:
            self._scroll_disp = float(max(0, v))
            self._scroll_target = self._scroll_disp  # animator sees equal → converges
        # Apply immediately (idempotent; one extra converged frame at most).
        # Without this, follow-driven offset changes (text arrival while the
        # user is scrolled up) would sit unapplied until the next wheel notch.
        self._start_scroll_anim()

    def _fresh_line_count(self) -> None:
        """Make sure the line count matches what is in the chat right now."""
        if (
            self._output_render_cache is None
            or self._output_render_cache_version != self._output_version
        ):
            self._render_output()

    def _max_offset(self) -> float:
        """Furthest the chat can scroll back: the top line at the top of the view."""
        self._fresh_line_count()
        info = getattr(self._output_window, "render_info", None)
        height = (info.window_height if info is not None else 0) or max(
            5, _term_size().lines - 9
        )
        return float(max(0, self._output_render_lines - height))

    def _request_scroll(self, delta: int) -> None:
        """User scroll input: move the target, let the animator glide there.

        Rapid wheel events / held page keys keep extending the target while a
        glide is already in flight, which composes into one continuous, fast
        motion with a natural decel — the momentum feel the old per-event
        teleports couldn't produce.
        """
        with self._scroll_anim_lock:
            self._scroll_target = min(
                self._max_offset(), max(0.0, self._scroll_target + float(delta))
            )
        self._start_scroll_anim()

    def _scroll_to(self, offset: int) -> None:
        """Absolute target — top/bottom jumps glide instead of teleporting."""
        with self._scroll_anim_lock:
            self._scroll_target = min(self._max_offset(), max(0.0, float(offset)))
        self._start_scroll_anim()

    def _start_scroll_anim(self) -> None:
        # Cheap (called from input handlers): set the flag if idle and spawn
        # one daemon thread. A running animator picks up the newer target on
        # its next frame — repeated starts are no-ops.
        with self._scroll_anim_lock:
            if self._scroll_anim_active:
                return
            self._scroll_anim_active = True
        threading.Thread(
            target=self._animate_scroll, name="sensei-scroll-anim", daemon=True
        ).start()

    def _animate_scroll(self) -> None:
        # Caught live 2026-10-25: this thread pegged one core at 100% for
        # 5+ hours while the screen sat visually static (only the header
        # clock moving — proof the glide, not the agent, was spinning).
        # Under a single static target this converges in well under a
        # second (SCROLL_TAU=0.05 makes convergence time scale-independent
        # of distance — even a 10,000-line jump settles in ~28 frames,
        # confirmed by direct test). So a glide still running seconds later
        # means something kept moving disp/target out from under it faster
        # than it could converge — the exact external trigger wasn't
        # reproducible after the fact. Rather than patch the one path found,
        # make the loop provably incapable of spinning forever regardless
        # of cause: a hard wall-clock ceiling force-converges it, and a
        # try/finally guarantees _scroll_anim_active can never get stuck
        # True (which would otherwise silently stop future scroll input
        # from ever spawning a new animator thread at all).
        MAX_GLIDE_SECONDS = 2.0
        last = time.perf_counter()
        start = last
        frame = 1.0 / SCROLL_FPS
        try:
            while True:
                time.sleep(frame)
                now = time.perf_counter()
                dt = now - last
                last = now
                with self._scroll_anim_lock:
                    disp = self._scroll_disp
                    target = self._scroll_target
                    timed_out = (now - start) > MAX_GLIDE_SECONDS
                    if disp == target or timed_out:
                        # Converged (or forced): land exactly on target so
                        # the final notch always takes effect, same as the
                        # normal-convergence contract before this fix.
                        self._scroll_disp = target
                        self._apply_scroll_to_render(int(round(target)))
                        return
                    self._scroll_disp = _eased_scroll_step(disp, target, dt)
                    disp = self._scroll_disp
                self._apply_scroll_to_render(int(round(disp)))
                try:
                    self._app.invalidate()
                except Exception:
                    pass
        finally:
            with self._scroll_anim_lock:
                self._scroll_anim_active = False

    def _wait_scroll_settled(self, timeout: float = 2.0) -> bool:
        """Block until the glide converges (tests; callers needing a settled
        viewport). False on timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._scroll_anim_lock:
                if self._scroll_disp == self._scroll_target:
                    return True
            time.sleep(0.005)
        return False

    def _record_history_entry(self, text: str) -> None:
        """Make `text` recallable via Up/Down this session — operator:
        "I need to be able to press up to edit the message."

        MUST be called from the main event-loop thread, before the input
        buffer's text gets cleared for the next line. Two real bugs found
        getting here, both confirmed by direct testing, not assumption:

        1. history_backward()/history_forward() (already wired to Up/Down
           in _completion_up/_completion_down) walk
           self._input.buffer._working_lines, an in-memory deque — NOT
           the persistent FileHistory object. Calling history.append_
           string() only writes to the backing file for a FUTURE
           session's lazy-loaded history; it never touches
           _working_lines, so Up recalled nothing no matter what.
        2. This was originally called from _safe_dispatch(), which runs
           in a background thread AFTER _submit() (main thread) had
           already cleared self._input.text — mutating Buffer state from
           a different thread than the one prompt_toolkit expects,
           racing the async FileHistory load task on the same event
           loop. Symptoms were exactly what a data race looks like:
           an extra blank entry appearing at the wrong index, and two
           messages' text mashed together on one line. Moved the call
           into _submit() itself (main thread, before each text-clear)
           and dropped the persistent-file write — recalling something
           from THIS session was the actual ask, not from a previous one.
        3. appendleft() (matching Buffer's own async bulk history-load,
           which prepends a whole batch of already-ordered PAST entries)
           is wrong for adding ONE new entry incrementally — it put each
           new submission at the OLDEST end, so Up recalled the FIRST
           message ever sent instead of the most recent one. append()
           is correct: grows the deque left-to-right in submission
           order — [msg1, msg2, ..., msgN, ''], working_index on the
           blank current line — so Up decrements toward the most recent
           prior message first, matching normal shell history semantics.

        Verified clean on the main thread: a 2-message sequence recalls
        newest-first on repeated Up, oldest-first on repeated Down, empty
        again after walking all the way back down — no race, no garbling.
        """
        if not text or not text.strip():
            return
        try:
            self._input.buffer._working_lines.append(text)
            self._input.buffer.working_index += 1
        except Exception:
            pass

    def _rewind_menu(self):
        """Arrow-key /rewind menu: newest 10 restore points, then a confirm card."""
        import checkpoints
        import settings_menu

        cps = checkpoints.list_checkpoints(None, 10)

        def choose(value: str) -> None:
            if value == "stop":
                return
            try:
                cp_id = int(value)
            except ValueError:
                return

            def confirm(action: str) -> None:
                if action != "yes":
                    self._menu = None
                    self._menu_visible = False
                    self._picker_container.content = Window(width=0, height=0)
                    try:
                        self._app.layout.focus(self._input)
                    except Exception:
                        pass
                    self.write("\n  Rewind cancelled.\n")
                    return
                ok, msg = checkpoints.rewind(None, cp_id)
                self.write("\n  " + ("✅ " if ok else "❌ ") + msg + "\n")
                self._menu = None
                self._menu_visible = False
                self._picker_container.content = Window(width=0, height=0)
                try:
                    self._app.layout.focus(self._input)
                except Exception:
                    pass

            self._menu = settings_menu.ChoiceMenu(
                "Restore checkpoint?",
                [("Yes, restore", "yes"), ("Cancel", "cancel")],
                confirm,
            )
            self._menu_visible = True
            self._draw_menu()

        options = [
            (
                f"{i}. {cp['label'] or 'checkpoint'} — "
                f"{cp['count']} file(s) [{cp['created']}]",
                str(cp["id"]),
            )
            for i, cp in enumerate(cps, 1)
        ]
        if not options:
            options = [("No checkpoints yet", "stop")]
        options.append(("Stop", "stop"))
        return settings_menu.ChoiceMenu("Rewind", options, choose)

    def _safe_dispatch(self, text: str) -> None:
        self.clear_suggestion()
        try:
            if self._on_submit:
                self._on_submit(text)
        except SystemExit:
            try:
                self._app.exit()
            except Exception:
                pass
        except Exception as e:
            self.write(f"\n[tui handler error: {e}]\n")

    # ── public API ─────────────────────────────────────────────

    def suggestion_token(self) -> int:
        """Current turn token for a next-prompt guess (see set_suggestion)."""
        return getattr(self, "_suggest_token", 0)

    def clear_suggestion(self) -> None:
        """Drop any shown next-prompt guess and void guesses still in flight."""
        self._suggest_token = self.suggestion_token() + 1
        try:
            self._input.buffer.suggestion = None
        except Exception:
            pass

    def set_suggestion(self, text: str, token: int) -> bool:
        """Show `text` as faint ghost text in the EMPTY input box.

        Ignored when the user has sent something since `token` was taken or
        has already started typing -- a late guess never lands on top of the
        next turn. Typing replaces it; Tab on the empty box fills it in."""
        from prompt_toolkit.auto_suggest import Suggestion

        if not text or token != self.suggestion_token():
            return False
        buf = self._input.buffer
        if buf.text:
            return False
        buf.suggestion = Suggestion(text)
        try:
            self._app.invalidate()
        except Exception:
            pass
        return True

    def start_thinking(self) -> None:
        """Switch the tip line into rotating [thinking] mode."""
        self._thinking = True
        self._thinking_started = time.time()
        self._thinking_last = 0.0  # force immediate refresh
        try:
            self._app.invalidate()
        except Exception:
            pass

    def stream_update(self, text) -> None:
        """Live preview of the reply the model is writing right now.

        A string replaces the preview with the reply typed so far ("" clears
        it, used when a lane fails half-way). None marks it finished: the
        preview stays on screen until the formatted reply is written, so the
        text never blinks out between the stream ending and the reply
        printing.
        """
        with self._output_lock:
            if text is None:
                self._stream_done = bool(self._stream_text)
            else:
                self._stream_text = stream_preview_text(text)
                self._stream_done = False
            self._output_version += 1
        try:
            self._app.invalidate()
        except Exception:
            pass

    def stop_thinking(self) -> None:
        """Return the tip line to idle mode."""
        self._thinking = False
        self._thinking_started = 0.0
        self._tip_last = 0.0  # force idle tip to refresh
        try:
            self._app.invalidate()
        except Exception:
            pass

    def set_label(self, label: str) -> None:
        # Stored kebab-case (aoe renames panes with it); shown as words.
        self._label = (label or "").strip().replace("-", " ")
        try:
            self._app.invalidate()
        except Exception:
            pass

    def set_chat_id(self, chat_id: str) -> None:
        # 2026-09-08: this method existed only in the master-ai-cli clone
        # while the caller in master_ai.main() lived in the ~/scripts copy
        # that actually runs -- so every turn AttributeError'd and the
        # supervisor respawned into the same crash. Fixed by merging the
        # two clones; keep caller and callee in one tree.
        self._chat_id = str(chat_id or "").strip()
        try:
            self._app.invalidate()
        except Exception:
            pass

    def set_subagents(self, snapshot) -> None:
        """Store the live sub-agent snapshot and repaint.

        2026-12-19: master_ai.draw_status_bar called this but the method did
        not exist; the AttributeError killed the worker thread on the first
        status paint, so the TUI drew but never read another keystroke
        ("Master AI is crashing").
        """
        self._subagents = snapshot
        try:
            self._app.invalidate()
        except Exception:
            pass

    def set_status(self, fields) -> None:
        """Accepts the new [[(tag, text), ...], ...] form — a list of
        FIELDS, each field a list of one-or-more (tag, text) sub-segments
        rendered back-to-back with no gap (e.g. MODEL's ["MODEL:" label,
        value] pair, each its own color); the "  and  " separator goes
        only BETWEEN fields, never inside one — see _render_status. Also
        accepts a plain string for backward compatibility (one uniform
        color, the old behavior)."""
        if isinstance(fields, str):
            fields = [[("status", fields)]] if fields else []
        self._status = fields or []
        try:
            self._app.invalidate()
        except Exception:
            pass

    def set_activity(self, text) -> None:
        """An idle chore started (`text`, e.g. "tidying the chat") or ended (None).
        It shows at the front of the status bar with a moving shimmer, and stays at
        least ACTIVITY_MIN_S so a quick chore is still seen. Any thread may call
        this; the bar's 0.25 s redraw moves the shimmer."""
        now = time.monotonic()
        current = getattr(self, "_activity", None)
        if text:
            self._activity = (str(text), now, None)
        elif current is not None:
            label, started, _until = current
            self._activity = (label, started, max(now, started + ACTIVITY_MIN_S))
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _activity_fragments(self, now: float | None = None) -> list:
        """The running chore's chip for the status bar, or [] when none is showing."""
        current = getattr(self, "_activity", None)
        if current is None:
            return []
        label, started, until = current
        now = time.monotonic() if now is None else now
        if until is not None and now >= until:
            self._activity = None
            return []
        return shimmer_fragments(f"🥷 {label}…", now - started)

    def _sel_lines(self):
        return sensei_selection.strip_ansi(self._output_render_text).split("\n")

    def _sel_clear(self):
        if self._sel_anchor is not None or self._sel_cursor is not None:
            self._sel_anchor = self._sel_cursor = None
            self._app.invalidate()

    def _sel_copy(self):
        """Copy the current selection; show a short notice in the legend."""
        a, b = self._sel_anchor, self._sel_cursor
        if a is None or b is None or a == b:
            return False
        text = sensei_selection.selected_text(self._sel_lines(), a, b)
        if not text:
            return False
        ok = _copy_to_clipboard(text)
        note = (
            f" 📋 copied {len(text)} chars"
            if ok
            else " ⚠ no clipboard tool (install xclip)"
        )
        self._sel_notice = (note, time.monotonic() + 3.0)
        self._app.invalidate()
        timer = threading.Timer(3.1, self._app.invalidate)
        timer.daemon = True
        timer.start()
        return ok

    def _chat_mouse(self, mouse_event):
        """Drag to select, release to copy. Double-click = word, triple = line.
        Wheel scrolling still falls through to the Window's own handler."""
        kind = mouse_event.event_type
        pos = (mouse_event.position.y, mouse_event.position.x)
        if kind == MouseEventType.MOUSE_DOWN:
            now = time.monotonic()
            last_t, last_pos, count = self._sel_clicks
            count = count + 1 if (last_pos == pos and now - last_t < 0.45) else 1
            self._sel_clicks = (now, pos, min(count, 3))
            lines = self._sel_lines()
            row = min(pos[0], len(lines) - 1) if lines else 0
            if count == 2 and lines:
                bounds = sensei_selection.word_bounds(lines[row], pos[1])
                if bounds:
                    self._sel_anchor, self._sel_cursor = (
                        (row, bounds[0]),
                        (row, bounds[1]),
                    )
                    self._sel_dragging = False
                    self._sel_copy()
                    return None
            if count >= 3 and lines:
                width = sum(
                    sensei_selection.get_cwidth(ch) for ch in lines[row].rstrip()
                )
                self._sel_anchor, self._sel_cursor = (row, 0), (row, max(width - 1, 0))
                self._sel_dragging = False
                self._sel_copy()
                return None
            self._sel_anchor = self._sel_cursor = pos
            self._sel_dragging = True
            return None
        if kind == MouseEventType.MOUSE_MOVE and self._sel_dragging:
            if pos != self._sel_cursor:
                self._sel_cursor = pos
                self._app.invalidate()
            return None
        if kind == MouseEventType.MOUSE_UP:
            was_dragging = self._sel_dragging
            self._sel_dragging = False
            if was_dragging and self._sel_anchor != self._sel_cursor:
                self._sel_copy()
            elif was_dragging:
                self._sel_clear()
                self._focus_chat()
            return None
        return NotImplemented

    def _focus_chat(self):
        """Move focus to the chat pane and switch Up/Down to scrolling."""
        self._chat_focused = True
        try:
            self._app.layout.focus(self._output_window)
        except Exception:
            pass
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _focus_input(self):
        """Move focus back to the input box and restore Up/Down history."""
        self._chat_focused = False
        try:
            self._app.layout.focus(self._input)
        except Exception:
            pass
        try:
            self._app.invalidate()
        except Exception:
            pass

    def write(self, text: str) -> None:
        if not text:
            return
        text = str(text)
        # Word-wrap before it ever reaches the Window's own wrap_lines,
        # which is a dumb character-column wrap (see _ansi_word_wrap's
        # docstring) and will otherwise split words mid-syllable on any
        # line that runs past the chat frame's width. -4 matches this
        # file's existing frame-border-overhead convention (see _term_size
        # call sites above); floor of 20 keeps a pathologically narrow
        # terminal from wrapping every single word onto its own line.
        chat_width = max(20, _term_size().columns - 4)
        text = _ansi_word_wrap(text, chat_width)
        # Chat-app behavior: follow the bottom only when the user is already
        # there. If they've scrolled up to read older output, preserve that
        # viewport by moving the scroll offset forward with the new lines.
        add_lines = max(1, text.count("\n"))
        with self._output_lock:
            if self._stream_done:
                self._stream_text = ""
                self._stream_done = False
            if self._scroll_offset > 0:
                self._scroll_offset += add_lines
            self._output_chunks.append(str(text))
            self._output_bytes += len(str(text))
            self._trim_output_buffer_locked()
            self._output_version += 1
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _trim_output_buffer_locked(self) -> None:
        """Bound the chat buffer in memory. Called with _output_lock held.

        Keeps the newest _OUTPUT_BUFFER_TRIM_TO bytes, oldest first-out,
        leaving ONE marker line where old text was cut. Offset semantics
        make this safe while the user is scrolled up: offset counts lines
        above the BOTTOM of the buffer, and the bottom tail is exactly what
        the trim preserves — the viewport stays put; the (now smaller)
        buffer just has less history above it.
        """
        total = self._output_bytes
        if total <= _OUTPUT_BUFFER_CAP_BYTES:
            return
        kept: list[str] = []
        running = 0
        for chunk in reversed(self._output_chunks):
            kept.append(chunk)
            running += len(chunk)
            if running >= _OUTPUT_BUFFER_TRIM_TO:
                break
        kept.reverse()
        self._output_chunks = [_OUTPUT_BUFFER_MARKER, *kept]
        self._output_bytes = sum(len(c) for c in self._output_chunks)

    def clear_output(self) -> None:
        with self._output_lock:
            self._output_chunks.clear()
            self._output_bytes = 0
            self._scroll_offset = 0
            self._output_version += 1
        try:
            self._app.invalidate()
        except Exception:
            pass

    def run(self, on_submit: Callable[[str], None]) -> None:
        """Blocks until the app exits. Caller is responsible for any stdout
        shimming — see _TUIStdout class in this module for a ready helper."""
        self._on_submit = on_submit
        self._app.run()

    def run_in_terminal(self, fn: Callable[[], object]):
        """Suspend the TUI, run a classic stdin/stdout block, then redraw."""
        return self._app.run_in_terminal(fn, in_executor=False)

    def _cycle_mode(self) -> str:
        """Move to the next mode (plan -> review -> auto -> plan) and return it.

        Runs the switch DIRECTLY through ``self._mode_now`` when master_ai has
        registered one. The old path submitted "mode <name>" like typed text,
        and typed text waits behind whatever the agent is doing: during a
        plan round or a model call the mode key looked dead and the switches
        piled up (2026-12-19, live: two queued "mode review" lines behind a
        failing plan debate). Without a direct handler it falls back to the
        submit path.
        """
        current = getattr(self, "_mode", "plan") or "plan"
        cycle = ("plan", "review", "auto")
        try:
            idx = cycle.index(current)
        except ValueError:
            idx = -1
        nxt = cycle[(idx + 1) % len(cycle)]
        direct = getattr(self, "_mode_now", None)
        if callable(direct):
            self._input.text = ""
            self._scroll_offset = 0
            threading.Thread(target=direct, args=(nxt,), daemon=True).start()
            return nxt
        text = f"mode {nxt}"
        self._input.text = ""
        self._scroll_offset = 0
        self.write("\n" + you_line(text, max(20, _term_size().columns - 4)) + "\n")
        if self._on_submit:
            threading.Thread(
                target=self._safe_dispatch, args=(text,), daemon=True
            ).start()
        return nxt

    def register_menu(self, name, factory):
        """Make bare `/name` open a float-over settings menu from factory()."""
        self._menu_factories[name] = factory

    def open_menu(self, name):
        factory = self._menu_factories.get(name)
        if factory is None:
            return
        self._menu = factory()
        self._menu_visible = True
        self._draw_menu()

    def _menu_key(self, key):
        if self._menu is None:
            return
        self._menu.handle_key(key)
        if self._menu.closed:
            self._menu_visible = False
            self._menu = None
            self._picker_container.content = Window(width=0, height=0)
            try:
                self._app.layout.focus(self._input)
            except Exception:
                pass
        else:
            self._draw_menu()
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _draw_menu(self):
        m = self._menu
        control = FormattedTextControl(
            lambda: FormattedText([(st, tx + "\n") for st, tx in m.render_lines()])
        )
        dialog = Dialog(
            title=m.title,
            body=Box(Window(control, height=max(1, len(m.rows)) + 1), padding=0),
            buttons=[],
            width=Dimension(preferred=74),
            with_background=True,
        )
        self._picker_container.content = to_container(dialog)
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _close_picker(self):
        """Hide the modal /model picker and return focus/keys to the main input."""
        self._picker_visible = False
        self._picker_container.content = Window(width=0, height=0)
        self._picker_radio = None
        self._picker_on_select = None
        try:
            self._app.layout.focus(self._input)
        except Exception:
            pass
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _show_picker(self, values, title, on_select):
        """Show one step of the modal picker: a RadioList of (label, value)
        pairs. Arrow keys move the highlight (RadioList's own bindings),
        Enter confirms (app-level binding in _build_keys(), filtered on
        self._picker_visible — reads self._picker_radio), Escape/Ctrl-C
        cancels. No typing at any step."""
        radio = RadioList(values=values)
        dialog = Dialog(
            title=title,
            body=HSplit([Box(radio, padding=0)]),
            buttons=[],
            width=Dimension(preferred=74),
            with_background=True,
        )
        self._picker_radio = radio
        self._picker_on_select = on_select
        # 2026-08-30: the actual bug — ConditionalContainer normalizes its
        # `content` via to_container() ONLY inside __init__ (verified by
        # reading prompt_toolkit's source). A runtime reassignment like
        # this one skips that step entirely, so an unconverted widget
        # wrapper (Dialog isn't itself a Container — it exposes one via
        # __pt_container__()) blew up on the next screen draw with
        # `AttributeError: 'Dialog' object has no attribute
        # 'write_to_screen'`, which prompt_toolkit's own top-level asyncio
        # exception handler caught and turned into the "Press ENTER to
        # continue..." loop that killed the session. to_container() here
        # does what __init__ does automatically.
        self._picker_container.content = to_container(dialog)
        self._picker_visible = True
        try:
            self._app.layout.focus(radio)
        except Exception:
            pass
        try:
            self._app.invalidate()
        except Exception:
            pass

    def _open_options_menu(self, base: str) -> None:
        """Float a menu of one command's options (see COMMAND_OPTION_GROUPS).
        A pick runs like a typed command; one that needs more words is put
        in the input box, ready to finish."""
        import settings_menu

        members = COMMAND_OPTION_GROUPS.get(base)
        if not members:
            return

        def _pick(command: str) -> None:
            if self._insert_payload_command(command):
                return
            self._run_menu_command(command)

        options = [(c, COMMAND_MENU_HINTS.get(c, "")) for c in members]
        self._menu = settings_menu.OptionsMenu(f" /{base} ", options, _pick)
        self._menu_visible = True
        self._draw_menu()

    def _run_menu_command(self, text: str) -> None:
        self._record_history_entry(text)
        self._scroll_offset = 0
        self.write("\n" + you_line(text, max(20, _term_size().columns - 4)) + "\n")
        if self._on_submit:
            threading.Thread(
                target=self._safe_dispatch, args=(text,), daemon=True
            ).start()

    def _open_model_picker(self):
        """Open the two-step arrow-key /model picker: provider list, then
        that provider's full model catalog. Everything runs inside this
        one long-lived Application — no nested Application, no
        run_in_terminal (that method doesn't exist on prompt_toolkit's
        Application in the installed version here — 3.0.52 — calling it
        used to surface as a "Press ENTER to continue..." loop from
        prompt_toolkit's own internals, before this was rewritten)."""
        if not self._model_catalog_fn:
            return
        try:
            providers = self._model_catalog_fn("", mode="providers")
        except Exception:
            providers = []
        if not providers:
            self.write(f"\n{Y}No provider keys configured — nothing to pick from.{X}\n")
            return

        def _after_model(model_id):
            if not model_id:
                return
            text = f"model {model_id}"
            self.write("\n" + you_line(text, max(20, _term_size().columns - 4)) + "\n")
            if self._on_submit:
                t = threading.Thread(
                    target=self._safe_dispatch, args=(text,), daemon=True
                )
                t.start()

        def _after_provider(provider):
            if not provider:
                return
            try:
                models = self._model_catalog_fn(provider) or []
            except Exception:
                models = []
            if not models:
                self._close_picker()
                self.write(f"\n{Y}No models found for provider '{provider}'.{X}\n")
                return
            model_values = [
                (pin, f"{disp}  {hint}" if hint else disp) for pin, disp, hint in models
            ]
            self._show_picker(
                model_values, f" {provider.upper()} Models ", _after_model
            )

        provider_values = [
            (key, f"{label}  {hint}" if hint else label)
            for key, label, hint in providers
        ]
        self._show_picker(provider_values, " Select Provider ", _after_provider)

    def scroll(self, direction: str, n: int = 10) -> None:
        if direction == "up":
            self._request_scroll(n)
        elif direction == "down":
            self._request_scroll(-n)
        elif direction == "top":
            self._scroll_to(10_000)
        elif direction == "bottom":
            self._scroll_to(0)
        try:
            self._app.invalidate()
        except Exception:
            pass

    def exit(self) -> None:
        try:
            self._app.exit()
        except Exception:
            pass

    def enable_number_confirm(
        self, check_fn: Callable[[str], bool], submit_fn: Callable[[str], None]
    ) -> None:
        """Single-key commits for numbered / yes-no prompts.

        check_fn(key) — return True when `key` is a valid answer to the choice
            currently on screen. Called with the raw key ("3", "y"), so the
            CALLER owns which keys are live. When no choice is active it must
            return False, which is what keeps ordinary typing untouched.
        submit_fn(key) — called with the accepted key. The value sent already
            carries its own trailing newline, so the blocked input() returns
            immediately. No Enter needed.

        Elijah 2026-04-21: "if I press the number, make sure it automatically
        enters. I don't wanna press one enter." Numbers without Enter is the
        target UX on his phone keyboard — Enter is a two-tap motion.
        2026-09-25: y/n added as aliases for the yes/no option of a prompt,
        translated to the prompt's own digit by the caller.

        Every letter and digit is bound, but the filter is strict, so a key
        only fires when the caller has declared it valid for the choice on
        screen. Outside a choice, nothing is bound in effect.

        Defects fixed here, all of which made this silently never fire:
        1. the filter also required an empty input field, so type-ahead
           residue made the key type instead of choose (user pressed the
           number AND Enter and concluded it was broken). The field is now
           cleared on commit rather than gating on it.
        2. registration was repeated per submit, stacking duplicate handlers
           that fired N times per press and left stale keys queued for the
           NEXT prompt. Now idempotent.
        3. the filter swallowed every exception and returned False, making a
           broken filter look identical to "no choice pending". Now logged.
        """
        if getattr(self, "_number_confirm_installed", False):
            return
        self._number_confirm_installed = True

        kb = self._app.key_bindings

        def _filter_for(key: str):
            def _f():
                try:
                    return bool(check_fn(key))
                except Exception as exc:  # was: silently False
                    try:
                        self.write(f"  [single-key filter error on {key!r}: {exc}]")
                    except Exception:
                        pass
                    return False

            return _f

        def _make_handler(key: str):
            def _h(event):
                try:
                    # Drop type-ahead so it can't ride along as the answer.
                    self._input.text = ""
                except Exception:
                    pass
                try:
                    submit_fn(key)
                except Exception as exc:
                    try:
                        self.write(f"  [single-key submit error on {key!r}: {exc}]")
                    except Exception:
                        pass

            return _h

        import string as _string

        for d in _string.digits + _string.ascii_lowercase + _string.ascii_uppercase:
            kb.add(d, filter=Condition(_filter_for(d)))(_make_handler(d))


__all__ = [
    "SenseiApp",
    "COMPLETER_WORDS",
    "LEGEND_WORDS",
    "IDLE_TIPS",
    "TUIStdout",
]


# Public alias for the stdout-shim helper (master_ai.py imports this)
TUIStdout = _TUIStdout
