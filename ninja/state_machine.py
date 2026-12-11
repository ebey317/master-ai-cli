#!/usr/bin/env python3
"""Thootie — Master AI desktop companion (avatar window + states).

Floating professional avatar: perpetual gentle hover, approval cards spawn
from the avatar (same window family, anchored beside it), living animation
variety, crisp PNG polish with theme-palette only.
"""

from __future__ import annotations

import enum
import json
import math
import os
import random
import re
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from scripts.theme import Theme, hex_to_rgb, load_theme  # noqa: E402

try:
    from ninja.card_markup import card_markup  # noqa: E402
except ImportError:  # run as a loose script
    from card_markup import card_markup  # type: ignore[no-redef]  # noqa: E402

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“(])")


def space_sentences(text: str, min_len: int = 45) -> str:
    """Card text is a small monospace box; a paragraph of back-to-back sentences
    reads as a wall. Put a blank line between sentences of flowing prose.
    List/table lines (indented, bulleted, numbered, "x - y") and short lines are
    left exactly as they are, and already-spaced text is unchanged."""
    out: list[str] = []
    for line in text.split("\n"):
        stripped = line.lstrip()
        prose = (
            len(line) >= min_len
            and line == stripped
            and not re.match(r"[▶▲▼•\-*|\d]", stripped)
            and " - " not in line
        )
        parts = _SENTENCE_SPLIT.split(line) if prose else [line]
        for i, part in enumerate(parts):
            out.append(part)
            if i < len(parts) - 1:
                out.append("")
    return "\n".join(out)


class ThootieState(enum.Enum):
    IDLE = "idle"
    WORKING = "working"
    TALKING = "talking"
    SORTING = "sorting"
    APPROVAL_INCOMING = "approval-incoming"
    APPROVAL_PRESENTED = "approval-presented"
    APPROVED_RUN = "approved-run"
    DENIED = "denied"
    EDIT = "edit"


@dataclass
class StatePayload:
    action_kind: str | None = None
    message: str | None = None


class ThootieStateMachine:
    def __init__(
        self,
        redraw_hook: Callable[[], None] | None = None,
        state_change_hook: Callable[[ThootieState, ThootieState], None] | None = None,
    ):
        self.state: ThootieState = ThootieState.IDLE
        self.payload: StatePayload = StatePayload()
        self._redraw_hook = redraw_hook or (lambda: None)
        self._state_change_hook = state_change_hook or (lambda _o, _n: None)

    def set_state(
        self, state: ThootieState, payload: StatePayload | None = None
    ) -> None:
        old = self.state
        self.state = state
        if payload is not None:
            self.payload = payload
        self._state_change_hook(old, state)
        self._redraw_hook()

    def describe(self) -> str:
        action = self.payload.action_kind or "idle"
        return f"{self.state.value} ({action})"


def drift_step(
    current: tuple[float, float],
    target: tuple[float, float],
    alpha: float = 0.04,
) -> tuple[float, float]:
    if not 0 < alpha <= 1:
        raise ValueError("alpha must be in (0, 1]")
    return (
        current[0] + (target[0] - current[0]) * alpha,
        current[1] + (target[1] - current[1]) * alpha,
    )


class LivingIdle:
    """Calm perpetual hover: single authority, capped displacement, slow tick.
    Returns (bob_x, bob_y, tilt, scale) each tick. ONE motion source for
    overlay: bob+drift composed here, capped per tick, halved amplitudes.
    """

    TICK_S = 0.12
    MAX_BOB_DISP_PER_TICK = 1.2

    def __init__(self, tick_s: float = 0.12) -> None:
        self.tick_s = tick_s
        self.bob_x = 0.0
        self.bob_y = 0.0
        self.bob_target_x = 0.0
        self.bob_target_y = 0.0
        self.bob_amp_x = 1.0
        self.bob_amp_y = 1.6
        self.phase_x = random.random() * math.tau
        self.phase_y = random.random() * math.tau
        self.phase_z = random.random() * math.tau
        self.period_x = 6.5
        self.period_y = 7.2
        self.tilt = 0.0
        self.tilt_target = 0.0
        self.scale = 1.0
        self.scale_target = 1.0
        self.reseed_ticks = 0
        self.micro_ticks = 0
        self._last_bob_x = 0.0
        self._last_bob_y = 0.0

    def _reseed(self) -> None:
        self.bob_amp_x = random.uniform(0.5, 2.2)
        self.bob_amp_y = random.uniform(0.8, 3.2)
        self.period_x = random.uniform(5.0, 12.0)
        self.period_y = random.uniform(5.5, 13.0)
        self.phase_x += random.uniform(-0.25, 0.25)
        self.phase_y += random.uniform(-0.25, 0.25)
        self.phase_z = self.phase_z * 0.85 + random.random() * math.tau * 0.15
        self.reseed_ticks = random.randint(60, 180)
        self.bob_target_x = random.uniform(-self.bob_amp_x, self.bob_amp_x) * 0.6
        self.bob_target_y = random.uniform(-self.bob_amp_y, self.bob_amp_y) * 0.6
        self.tilt_target = random.uniform(-0.04, 0.04)
        self.scale_target = random.uniform(0.985, 1.025)

    def tick(self) -> tuple[float, float, float, float]:
        if self.reseed_ticks <= 0:
            self._reseed()
        else:
            self.reseed_ticks -= 1

        wx = 2 * math.pi / self.period_x
        wy = 2 * math.pi / self.period_y
        self.phase_x += wx * self.tick_s
        self.phase_y += wy * self.tick_s
        self.phase_z += (2 * math.pi / 14.0) * self.tick_s

        sine_x = math.sin(self.phase_x) * self.bob_amp_x * 0.25
        sine_y = math.sin(self.phase_y) * self.bob_amp_y * 0.25
        sine_x += 0.10 * math.sin(self.phase_x * 0.37 + self.phase_z) * self.bob_amp_x
        sine_y += (
            0.10 * math.sin(self.phase_y * 0.31 + self.phase_z * 0.67) * self.bob_amp_y
        )

        if random.random() < 0.05:
            self.bob_target_x += random.uniform(-0.3, 0.3)
            self.bob_target_x = max(
                -self.bob_amp_x, min(self.bob_amp_x, self.bob_target_x)
            )
        if random.random() < 0.05:
            self.bob_target_y += random.uniform(-0.3, 0.3)
            self.bob_target_y = max(
                -self.bob_amp_y, min(self.bob_amp_y, self.bob_target_y)
            )
        if random.random() < 0.02:
            self.bob_target_x = random.uniform(-self.bob_amp_x, self.bob_amp_x) * 0.5
        if random.random() < 0.02:
            self.bob_target_y = random.uniform(-self.bob_amp_y, self.bob_amp_y) * 0.5

        jitter_x = random.uniform(-0.14, 0.14)
        jitter_y = random.uniform(-0.16, 0.16)
        tx = 0.30 * sine_x + 0.70 * self.bob_target_x + jitter_x
        ty = 0.30 * sine_y + 0.70 * self.bob_target_y + jitter_y

        self.bob_x = drift_step((self.bob_x, 0), (tx, 0), 0.18)[0]
        self.bob_y = drift_step((self.bob_y, 0), (ty, 0), 0.16)[0]

        dx = self.bob_x - self._last_bob_x
        dy = self.bob_y - self._last_bob_y
        if abs(dx) > self.MAX_BOB_DISP_PER_TICK:
            self.bob_x = self._last_bob_x + math.copysign(
                self.MAX_BOB_DISP_PER_TICK, dx
            )
        if abs(dy) > self.MAX_BOB_DISP_PER_TICK:
            self.bob_y = self._last_bob_y + math.copysign(
                self.MAX_BOB_DISP_PER_TICK, dy
            )
        self._last_bob_x, self._last_bob_y = self.bob_x, self.bob_y

        if random.random() < 0.03:
            self.tilt_target = random.uniform(-0.05, 0.05)
        self.tilt = drift_step((self.tilt, 0), (self.tilt_target, 0), 0.06)[0]

        if random.random() < 0.02:
            self.scale_target = random.uniform(0.985, 1.03)
        self.scale = drift_step((self.scale, 0), (self.scale_target, 0), 0.05)[0]

        if abs(self.bob_x) < 0.06 and abs(self.bob_y) < 0.06:
            self.bob_x += random.uniform(-0.15, 0.15)
            self.bob_y += random.uniform(-0.15, 0.15)

        return (self.bob_x, self.bob_y, self.tilt, self.scale)


# ---------------------------------------------------------------------------
# GTK overlay — floating professional avatar
# ---------------------------------------------------------------------------

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    import cairo as _cairo
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

    _GTK_AVAILABLE = True
except Exception:  # pragma: no cover
    _GTK_AVAILABLE = False
    Gtk = None  # type: ignore
    Gdk = None  # type: ignore
    GdkPixbuf = None  # type: ignore
    _cairo = None  # type: ignore


# Patrol killed: avatar parks near corner, only gentle hover. No large drifts.
_WAYPOINTS = [
    (0.02, 0.02),  # top-left (owner preference)
    (0.02, 0.92),  # bottom-left
    (0.88, 0.92),  # bottom-right (pulled in so ACTIVE fits)
]
PATROL_ENABLED = False
PATROL_ALPHA = 0.0  # disabled
_EXCLUDED_NOTIFICATION_CORNER = (0.98, 0.02)

# Operator drag anchor (2026-10-31): where the operator dropped the
# avatar is where it stays, across presentations and processes. The
# drift tick and show() resolve their base position through here.
_ANCHOR_FILE = Path.home() / ".config" / "ai-controller" / "overlay_pos.json"


def _load_user_anchor(path: Path = _ANCHOR_FILE) -> tuple[int, int] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return (int(data["x"]), int(data["y"]))
    except Exception:
        return None


def _save_user_anchor(x: int, y: int, path: Path = _ANCHOR_FILE) -> None:
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps({"x": int(x), "y": int(y)}), encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        pass


def _resolve_base(
    user_pos: tuple[int, int] | None, waypoint: tuple[int, int]
) -> tuple[int, int]:
    return user_pos if user_pos is not None else waypoint


_AVATAR_PATHS: dict[str, Path] = {
    "ninja": Path.home() / "master-ai-cli" / "ninja" / "assets" / "ninja_avatar.png",
    "tahuti": Path.home() / "projects" / "tahuti" / "assets" / "tahuti_avatar.png",
    "viking": Path.home() / "master-ai-cli" / "ninja" / "assets" / "viking_avatar.png",
}


def _avatar_path(agent: str) -> Path | None:
    path = _AVATAR_PATHS.get(agent)
    if path and path.exists():
        return path
    for p in _AVATAR_PATHS.values():
        if p.exists():
            return p
    return None


def _ensure_display() -> None:
    if _GTK_AVAILABLE and "DISPLAY" not in os.environ:
        try:
            display = Gdk.Display.get_default()  # type: ignore[union-attr]
        except Exception:
            display = None
        if display is None:
            os.environ["DISPLAY"] = ":0"


def _build_css(theme: Theme) -> bytes:
    return f"""
window {{
    background-color: transparent;
}}
#panel {{
    background-color: transparent;
    border: none;
    padding: 0;
}}
#avatar-area {{
    background-color: transparent;
}}
#title {{
    color: {theme.accent};
    font-family: sans-serif;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 3px;
    margin-bottom: 6px;
}}
#state {{
    color: {theme.text_secondary};
    font-family: sans-serif;
    font-size: 10px;
    letter-spacing: 2px;
    margin-top: 2px;
}}
#card {{
    color: {theme.text};
    font-family: monospace;
    font-size: 13px;
}}
#card label {{
    color: {theme.text_secondary};
}}
button {{
    background-image: none;
    background-color: {theme.surface};
    color: {theme.text};
    border: 1px solid {theme.border};
    border-radius: 999px;
    box-shadow: none;
    text-shadow: none;
    font-family: sans-serif;
    font-size: 12px;
    font-weight: 600;
    padding: 8px 12px;
    margin: 3px;
}}
button:hover {{
    background-color: {theme.border};
    border-color: {theme.accent};
}}
button.primary {{
    background-color: {theme.accent};
    color: {theme.background};
    border-color: {theme.accent};
}}
button.primary:hover {{
    background-color: {theme.text};
    border-color: {theme.text};
}}
button.stop {{
    background-color: transparent;
    color: {theme.accent};
    border-color: {theme.accent};
    font-size: 11px;
    letter-spacing: 1px;
}}
button.stop:hover {{
    background-color: {theme.accent};
    color: {theme.background};
}}
button.selected {{
    background-color: {theme.accent};
    color: {theme.background};
    border-color: {theme.accent};
}}
button.success {{
    background-color: {theme.pin};
    color: {theme.background};
    border-color: {theme.pin};
}}
""".encode()


_OPAQUE_CSS_TAIL = """
window {{
    background-color: {bg};
    border: 1px solid {accent};
    border-radius: 18px;
    box-shadow: 0 8px 30px rgba(0, 0, 0, 0.6);
}}
#panel {{
    background-color: {bg};
    border: none;
    border-radius: 18px;
    padding: 16px;
}}
"""


def _build_css_active(theme: Theme) -> bytes:
    base = _build_css(theme).decode("utf-8")
    tail = _OPAQUE_CSS_TAIL.format(bg=theme.background, accent=theme.accent)
    return (base + tail).encode("utf-8")


_STATE_WORDS = {
    "IDLE": "READY",
    "TALKING": "SPEAKING",
    "WORKING": "WORKING",
    "SORTING": "THINKING",
    "APPROVAL_INCOMING": "ONE MOMENT",
    "APPROVAL_PRESENTED": "NEEDS YOUR OK",
    "APPROVED_RUN": "APPROVED",
    "DENIED": "DENIED",
    "EDIT": "EDITING",
}


def _friendly_state(state: Any) -> str:
    """Plain words for the status line; the raw state name is internal."""
    raw = str(getattr(state, "name", state)).upper().replace("-", "_")
    return _STATE_WORDS.get(raw, raw.replace("_", " "))


_STOP_SCRIPT = Path.home() / "ai-controller" / "scripts" / "tahuti_stop.py"


def stop_agent_work(script: Path = _STOP_SCRIPT) -> bool:
    """The card's STOP button: this window never has keyboard focus, so a tap
    stands in for Ctrl+C."""
    import subprocess as _sp
    import sys as _sys

    if not script.exists():
        return False
    _sp.Popen([_sys.executable, str(script)], start_new_session=True)
    return True


class ThootieOverlay:
    """Floating professional avatar — perpetual hover, spawn-from-avatar cards."""

    IDLE_SIZE = 128
    AVATAR_SIZE = 108
    ACTIVE_WIDTH = 380  # phone-width column; height fits the content
    ACTIVE_HEIGHT = 280  # default until a card sets its text
    MIN_CARD_HEIGHT = 370
    MAX_CARD_HEIGHT = 620  # hard ceiling: longer text scrolls inside the card
    CARD_CHROME_HEIGHT = 330  # header + buttons + padding around the text

    SHAKE_AMP = 2
    SHAKE_DURATION = 15
    FLOURISH_DURATION = 25
    FLOURISH_SPIN = 0.0
    SPAWN_DURATION = 3  # ~0.4 s: card and avatar come on together, quickly
    MAX_DISP_PER_TICK = 3.0  # total window move cap per tick (few px)
    TICK_MS = 120

    _PALETTE = {
        ThootieState.IDLE: "accent",
        ThootieState.WORKING: "accent",
        ThootieState.SORTING: "accent",
        ThootieState.APPROVAL_INCOMING: "accent",
        ThootieState.APPROVAL_PRESENTED: "accent",
        ThootieState.APPROVED_RUN: "pin",
        ThootieState.DENIED: "text_secondary",
        ThootieState.EDIT: "accent",
    }

    def __init__(
        self, waypoint_index: int = 0, theme: Theme | None = None, agent: str = "ninja"
    ):
        if not _GTK_AVAILABLE:
            raise RuntimeError("GTK3 not available")
        _ensure_display()
        if Gdk.Display.get_default() is None:  # type: ignore[union-attr]
            raise RuntimeError("no GTK display available")

        self._theme = theme or load_theme()
        self._agent = agent
        self._base_pixbuf: GdkPixbuf.Pixbuf | None = None  # type: ignore[valid-type]

        self._win = Gtk.Window(type=Gtk.WindowType.POPUP)
        self._win.set_keep_above(True)
        self._win.set_decorated(False)
        self._win.set_skip_taskbar_hint(True)
        self._win.set_skip_pager_hint(True)
        self._win.set_accept_focus(False)
        self._win.set_default_size(self.IDLE_SIZE, self.IDLE_SIZE)

        screen = self._win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self._win.set_visual(visual)
        self._win.set_app_paintable(True)
        # Draggable card (2026-10-31): operator moves it like the slide
        # keyboard — POPUP windows have no title bar. Presses on buttons
        # are consumed by the buttons first, so clicks still work.
        self._drag = None
        self._win.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self._win.connect("button-press-event", self._on_drag_begin)
        self._win.connect("motion-notify-event", self._on_drag_motion)
        self._win.connect("button-release-event", self._on_drag_end)
        self._css_provider = Gtk.CssProvider()
        self._css_provider.load_from_data(_build_css(self._theme))
        Gtk.StyleContext.add_provider_for_screen(
            screen, self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # Phone-style card: one narrow, tall column. Header row (portrait,
        # name + status, STOP), then the details, then the buttons.
        self._panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._panel.set_name("panel")
        self._win.add(self._panel)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        left.set_size_request(self.IDLE_SIZE, self.IDLE_SIZE)
        left.set_halign(Gtk.Align.CENTER)
        self._avatar = self._make_avatar_area()
        left.pack_start(self._avatar, True, True, 0)
        top.pack_start(left, False, False, 0)

        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        names.set_valign(Gtk.Align.CENTER)
        self._agent_label = Gtk.Label(label=self._agent.upper())
        self._agent_label.set_name("title")
        self._agent_label.set_xalign(0.0)
        names.pack_start(self._agent_label, False, False, 0)
        self._state_label = Gtk.Label(label=ThootieState.IDLE.value.upper())
        self._state_label.set_name("state")
        self._state_label.set_xalign(0.0)
        names.pack_start(self._state_label, False, False, 0)
        top.pack_start(names, True, True, 0)

        # (kept for callers that set it; the header already names the agent)
        self._title_label = Gtk.Label(label=f"{self._agent.upper()} RUN CARD")
        self._stop_button = Gtk.Button(label="■ STOP")
        self._stop_button.set_can_focus(False)
        self._stop_button.get_style_context().add_class("stop")
        self._stop_button.set_size_request(84, 36)  # still big enough to tap
        self._stop_button.set_valign(Gtk.Align.CENTER)
        self._stop_button.connect("clicked", lambda _b: stop_agent_work())
        self._stop_button.set_no_show_all(True)
        top.pack_end(self._stop_button, False, False, 0)
        self._panel.pack_start(top, False, False, 0)

        # Details + buttons live below the header, hidden until a card shows
        self._right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._right.set_no_show_all(True)

        self._card_label = Gtk.Label(label="")
        self._card_label.set_name("card")
        self._card_label.set_xalign(0.0)
        self._card_label.set_yalign(0.0)
        self._card_label.set_line_wrap(True)
        self._card_label.set_line_wrap_mode(2)
        self._card_scroll = Gtk.ScrolledWindow()
        self._card_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._card_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        self._card_scroll.set_overlay_scrolling(False)  # a real, visible scrollbar
        self._card_scroll.add(self._card_label)
        self._right.pack_start(self._card_scroll, True, True, 0)
        # "more below" cue: shown only while there is unread text under the fold
        self._more_hint = Gtk.Label(label="▼  more below, scroll to read")
        self._more_hint.set_name("state")
        self._more_hint.set_xalign(0.0)
        self._more_hint.set_no_show_all(True)
        self._right.pack_start(self._more_hint, False, False, 0)
        _adj = self._card_scroll.get_vadjustment()
        _adj.connect("changed", lambda *_a: self._update_more_hint())
        _adj.connect("value-changed", lambda *_a: self._update_more_hint())

        self._button_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._button_box.set_halign(Gtk.Align.FILL)
        self._button_box.set_valign(Gtk.Align.END)
        self._button_box.set_no_show_all(True)
        self._right.pack_start(self._button_box, False, False, 0)

        self._panel.pack_start(self._right, True, True, 0)

        self._waypoint_index = waypoint_index % len(_WAYPOINTS)
        self._target_index = self._waypoint_index
        self._pos: list[float] = [0.0, 0.0]
        self._user_pos: tuple[int, int] | None = _load_user_anchor()
        # Declared only: the drift tick creates them on its first pass.
        self._last_win_x: float
        self._last_win_y: float
        self._pulse_on = False
        self._clickthrough = True
        self._active = False
        self._approval_verdict: str | None = None
        self._approval_loop: Any | None = None
        self._aw = self.ACTIVE_WIDTH  # current card size (content-fitted)
        self._ah = self.ACTIVE_HEIGHT

        self._living_idle = LivingIdle(tick_s=0.12)
        self._shake_phase = 0.0
        self._avatar_scale = 1.0
        self._avatar_angle = 0.0
        self._jaw = 0.0  # lip-sync: vertical jaw oscillation while speaking
        self._pre_talk = ThootieState.IDLE  # state to restore after TALKING
        self._speak_check_at = 0.0
        self._speaking = False
        self._shake_remaining = 0
        self._flourish_remaining = 0
        self._spawn_remaining = 0
        self._spawn_progress = 1.0
        self._state_pulse = 0.0  # per-state time accumulator

        self.machine = ThootieStateMachine(
            redraw_hook=self._on_state_change,
            state_change_hook=self._on_state_change,
        )
        self._win.connect("delete-event", self._on_window_delete)
        self._win.connect("realize", self._make_clickthrough)
        self._win.connect("map-event", self._make_clickthrough)

        signal.signal(signal.SIGUSR2, self._sigusr2)

        self._set_active(False)

    def _make_avatar_area(self) -> Any:
        area = Gtk.DrawingArea()
        area.set_size_request(self.AVATAR_SIZE, self.AVATAR_SIZE)
        area.set_name("avatar-area")
        area.connect("draw", self._draw_avatar)
        return area

    def _load_base_pixbuf(self) -> GdkPixbuf.Pixbuf | None:
        path = _avatar_path(self._agent)
        if not path:
            return None
        try:
            # Fit the WIDTH of the circle (portraits are tall); the top of
            # the image, where the face is, is aligned to the circle.
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(
                str(path), self.AVATAR_SIZE, -1, True
            )
        except Exception:
            return None

    def _draw_avatar(self, widget: Gtk.DrawingArea, cr: Any) -> bool:
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        if self._base_pixbuf is None:
            self._base_pixbuf = self._load_base_pixbuf()

        cx, cy = w / 2.0, h / 2.0
        cr.save()
        if hasattr(cr, "set_antialias"):
            cr.set_antialias(_cairo.ANTIALIAS_BEST)

        # Apply living tilt/scale with centered origin
        cr.translate(cx, cy)
        if self._avatar_angle:
            cr.rotate(self._avatar_angle)
        if self._avatar_scale != 1.0 or self._jaw != 0.0:
            cr.scale(self._avatar_scale, self._avatar_scale * (1.0 + self._jaw))

        if self._base_pixbuf:
            pw = self._base_pixbuf.get_width()
            ph = self._base_pixbuf.get_height()
            # A round portrait inside an accent ring reads as a profile photo,
            # not a pasted rectangle.
            radius = min(pw, ph) / 2.0
            top = -radius  # align the top of the portrait (the face) to the circle
            cr.save()
            cr.arc(0, 0, radius, 0, 2 * math.pi)
            cr.clip()
            Gdk.cairo_set_source_pixbuf(cr, self._base_pixbuf, -pw / 2.0, top)
            cr.paint()
            cr.restore()
            try:
                ring = hex_to_rgb(self._theme.accent)
                cr.set_source_rgba(
                    ring[0], ring[1], ring[2], 1.0 if self._active else 0.55
                )
                cr.set_line_width(2.5 if self._active else 1.5)
                cr.arc(0, 0, radius - 1.0, 0, 2 * math.pi)
                cr.stroke()
            except Exception:
                pass
        else:
            # Theme-palette fallback: no gray boxes, use theme surface + accent
            try:
                r, g, b = hex_to_rgb(self._theme.surface)
                cr.set_source_rgba(r, g, b, 0.9)
                cr.arc(0, 0, min(w, h) * 0.42, 0, 2 * math.pi)
                cr.fill()
                r2, g2, b2 = hex_to_rgb(self._theme.accent)
                cr.set_source_rgba(r2, g2, b2, 1.0)
                cr.select_font_face(
                    "monospace", _cairo.FONT_SLANT_NORMAL, _cairo.FONT_WEIGHT_BOLD
                )
                cr.set_font_size(44)
                text = self._agent[0].upper() if self._agent else "?"
                ext = cr.text_extents(text)
                cr.move_to(-ext.width / 2.0, ext.height / 2.0)
                cr.show_text(text)
            except Exception:
                pass
        cr.restore()
        return False

    def _refresh_avatar(self) -> None:
        self._base_pixbuf = None
        old = self._avatar
        self._avatar = self._make_avatar_area()
        parent = old.get_parent()
        if parent:
            parent.remove(old)
            parent.pack_start(self._avatar, True, True, 0)
            parent.reorder_child(self._avatar, 0)
            parent.show_all()

    def _make_clickthrough(self, *args):
        # Grabbable (2026-10-31): the operator drags the avatar out of
        # the way, so the window takes pointer events in every state.
        # It used to go pass-through whenever it was not approving,
        # which made the drag handlers unreachable exactly while the
        # card sits on the desktop. Focus is still never stolen while
        # idle; only the pass-through is gone.
        self._win.set_accept_focus(not self._clickthrough)
        gdkwin = self._win.get_window()
        if gdkwin:
            gdkwin.set_pass_through(False)

    def _sigusr2(self, _signum, _frame):
        states = list(ThootieState)
        idx = states.index(self.machine.state)
        self.machine.set_state(states[(idx + 1) % len(states)])

    def _advance_corner(self) -> None:
        if PATROL_ENABLED:
            self._waypoint_index = self._target_index
            self._target_index = (self._target_index + 1) % len(_WAYPOINTS)

    def _on_state_change(self, *args) -> None:
        changed = False
        new_state = None
        if len(args) == 2 and isinstance(args[0], ThootieState) and args[0] != args[1]:
            changed = True
            new_state = args[1]
            self._advance_corner()
            if new_state == ThootieState.DENIED:
                self._shake_remaining = self.SHAKE_DURATION
            elif new_state == ThootieState.APPROVED_RUN:
                self._flourish_remaining = self.FLOURISH_DURATION
            elif new_state == ThootieState.APPROVAL_INCOMING:
                # Spawn flourish for incoming approval — pulse incoming
                self._spawn_remaining = self.SPAWN_DURATION
                self._spawn_progress = 0.0
            self._state_pulse = 0.0

        self._state_label.set_text(_friendly_state(self.machine.state))
        self._win.queue_draw()

    def set_agent(self, agent: str) -> None:
        self._agent = agent
        self._agent_label.set_text(agent.upper())
        self._title_label.set_text(f"{agent.upper()} RUN CARD")
        self._refresh_avatar()

    def card_height_for(self, label_height: int) -> int:
        """Window height for a card whose text needs *label_height* pixels:
        as tall as the text needs, never past the maximum."""
        want = label_height + self.CARD_CHROME_HEIGHT
        return max(self.MIN_CARD_HEIGHT, min(self.MAX_CARD_HEIGHT, int(want)))

    def _measure_text_height(self, width_px: int) -> int:
        """Pixels the card text needs at *width_px*. Measured with Pango
        directly: a hidden GTK label (the card starts hidden) reports 0."""
        from gi.repository import Pango

        layout = self._card_label.create_pango_layout(None)
        font = Pango.FontDescription("monospace")
        font.set_absolute_size(13 * Pango.SCALE)  # matches #card in the CSS
        layout.set_font_description(font)
        layout.set_markup(self._card_label.get_label() or "", -1)
        layout.set_width(int(width_px) * Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        return int(layout.get_pixel_size()[1] * 1.06) + 8

    def _fit_card(self) -> None:
        """Size the card to its text (up to the maximum) and keep it on screen."""
        try:
            text_w = max(160, self._aw - 78)
            nat = self._measure_text_height(text_w)
            self._ah = self.card_height_for(nat)
            self._card_label.set_size_request(text_w, -1)
            if self._active:
                self._win.resize(self._aw, self._ah)
                self._clamp_on_screen(self._aw, self._ah)
        except Exception:
            pass
        self._update_more_hint()

    def _update_more_hint(self) -> None:
        try:
            adj = self._card_scroll.get_vadjustment()
            more = adj.get_value() + adj.get_page_size() < adj.get_upper() - 2
            if more:
                self._more_hint.set_no_show_all(False)
                self._more_hint.show()
            else:
                self._more_hint.hide()
        except Exception:
            pass

    def set_card_text(self, text: str, prose: bool = False) -> None:
        """`prose=True` (an ANSWER being read) puts a blank line between sentences.
        Approval and command cards must show their text exactly as given — a command
        or path being approved must never be re-flowed."""
        if prose:
            self._card_label.set_text(space_sentences(text))
            self._fit_card()
            return
        try:
            self._card_label.set_markup(
                card_markup(text, self._theme.text_secondary, self._theme.text)
            )
        except Exception:
            self._card_label.set_text(text)  # styling must never block the words
        self._fit_card()

    def _set_active(self, active: bool) -> None:
        self._active = active
        if active:
            self._agent_label.show()
            self._state_label.show()
            self._right.set_no_show_all(False)
            self._right.show_all()
            self._stop_button.set_no_show_all(False)
            self._stop_button.show()
            self._clickthrough = False
            self._css_provider.load_from_data(_build_css_active(self._theme))
            # Spawn animation: card emerges FROM avatar
            self._spawn_remaining = self.SPAWN_DURATION
            self._spawn_progress = 0.0
            # Start small, grow to active size for spawn-from-avatar feel
            self._win.resize(self.IDLE_SIZE + 20, self.IDLE_SIZE + 20)
            self._clamp_on_screen(self._aw, self._ah)
        else:
            self._agent_label.hide()
            self._state_label.hide()
            self._right.set_no_show_all(True)
            self._right.hide()
            self._stop_button.hide()
            self._win.resize(self.IDLE_SIZE, self.IDLE_SIZE)
            self._clickthrough = True
            self._css_provider.load_from_data(_build_css(self._theme))
            self._spawn_progress = 1.0
            self._spawn_remaining = 0
        self._make_clickthrough()

    def clear_buttons(self) -> None:
        for child in self._button_box.get_children():
            self._button_box.remove(child)
        self._button_box.set_no_show_all(True)
        self._button_box.hide()

    def add_approval_buttons(
        self,
        labels: dict[str, str] | None = None,
        callback: Callable[[str], None] | None = None,
    ) -> None:
        self.clear_buttons()
        labels = labels or {
            "once": "Approve once",
            "session": "Approve session",
            "always": "Approve always",
            "deny": "Deny",
        }
        row: Any = None
        for i, (key, label) in enumerate(labels.items()):
            if i % 2 == 0:  # two buttons per row keeps the card compact
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
                row.set_homogeneous(True)
                self._button_box.pack_start(row, False, False, 0)
            btn = Gtk.Button(label=label)
            btn.set_can_focus(False)
            if key in ("once", "yes", "approve"):
                btn.get_style_context().add_class("primary")
            btn.connect("clicked", lambda _b, k=key: callback(k) if callback else None)
            row.pack_start(btn, True, True, 0)
        self._button_box.set_no_show_all(False)
        self._button_box.show_all()

    def _finish_confirm(self, verdict: str) -> None:
        self._approval_verdict = verdict
        if self._approval_loop and self._approval_loop.is_running():
            self._approval_loop.quit()

    def _show_always_confirm(self) -> None:
        self.clear_buttons()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.END)
        label = Gtk.Label(label="Approve always?")
        label.set_name("card")
        box.pack_start(label, False, False, 0)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        yes = Gtk.Button(label="Yes")
        yes.set_can_focus(False)
        yes.get_style_context().add_class("success")
        yes.connect("clicked", lambda _b: self._finish_confirm("always"))
        no = Gtk.Button(label="No")
        no.set_can_focus(False)
        no.connect("clicked", lambda _b: self._finish_confirm("deny"))
        btn_box.pack_start(yes, True, True, 0)
        btn_box.pack_start(no, True, True, 0)
        box.pack_start(btn_box, False, False, 0)

        self._button_box.pack_start(box, True, True, 0)
        self._button_box.set_no_show_all(False)
        self._button_box.show_all()

    def present_approval(
        self, timeout: int | None = 120, labels: dict[str, str] | None = None
    ) -> str:
        if self._approval_loop is not None:
            return "deny"
        self._approval_verdict = None
        self._approval_loop = GLib.MainLoop()

        def on_verdict(key: str) -> None:
            if key == "always":
                self._show_always_confirm()
            else:
                self._finish_confirm(key)

        self.add_approval_buttons(labels, callback=on_verdict)
        self._set_active(True)
        self.machine.set_state(
            ThootieState.APPROVAL_PRESENTED,
            StatePayload(action_kind="approval"),
        )

        self._timer_id: Any = None
        if timeout is not None and timeout > 0:
            self._timer_id = GLib.timeout_add_seconds(timeout, self._on_timeout)

        try:
            self._approval_loop.run()
        finally:
            # Whatever ended the wait (verdict, timeout, an exception), the
            # card must come down and the loop must reset, or the next
            # approval is refused as "already open" and the old card stays
            # on screen with nothing serving its buttons.
            if self._timer_id is not None:
                GLib.source_remove(self._timer_id)
                self._timer_id = None
            self._approval_loop = None
            self.clear_buttons()

        return self._approval_verdict or "deny"

    def _on_timeout(self) -> bool:
        if self._approval_loop and self._approval_loop.is_running():
            self._approval_verdict = "deny"
            self._approval_loop.quit()
        return False

    def _on_window_delete(self, _window: Any, _event: Any) -> bool:
        """Window-manager close is an explicit fail-closed denial."""
        if self._approval_loop is not None:
            self._finish_confirm("deny")
        return True

    def park_idle(self) -> None:
        self.clear_buttons()
        self.set_card_text("")
        self._set_active(False)
        self.machine.set_state(ThootieState.IDLE)

    def show(self) -> None:
        x, y = _resolve_base(self._user_pos, self._waypoint_px(self._waypoint_index))
        self._pos = [float(x), float(y)]
        self._win.show_all()
        self._win.move(x, y)
        if self._active:
            self._clamp_on_screen(self._aw, self._ah)
        GLib.timeout_add(self.TICK_MS, self._drift_tick)

    def _waypoint_px(self, index: int) -> tuple[int, int]:
        screen = self._win.get_screen()
        sw = screen.get_width()
        sh = screen.get_height()
        fx, fy = _WAYPOINTS[index % len(_WAYPOINTS)]
        # Clamp active window fully on-screen; idle is small so original math works
        base_w = self._aw if self._active else self.IDLE_SIZE
        base_h = self._ah if self._active else self.IDLE_SIZE
        return (int((sw - base_w) * fx), int((sh - base_h) * fy))

    def _clamp_on_screen(self, w: int, h: int) -> None:
        screen = self._win.get_screen()
        sw = screen.get_width()
        sh = screen.get_height()
        x, y = self._win.get_position()
        self._win.move(max(0, min(x, sw - w)), max(0, min(y, sh - h)))

    def _on_drag_begin(self, _w, event) -> bool:
        """Draggable card (2026-10-31): like the slide keyboard. Button
        presses on approval buttons are consumed first, so clicks work."""
        if event.button != 1:
            return False
        try:
            x, y = self._win.get_position()
            self._drag = (event.x_root - x, event.y_root - y)
        except Exception:
            self._drag = None
        return False

    def _on_drag_motion(self, _w, event) -> bool:
        if not self._drag:
            return False
        try:
            dx, dy = self._drag
            self._pos = [event.x_root - dx, event.y_root - dy]
            self._win.move(int(self._pos[0]), int(self._pos[1]))
        except Exception:
            pass
        return False

    def _on_drag_end(self, _w, _event) -> bool:
        if not self._drag:
            return False
        self._drag = None
        try:
            # From the pointer-tracked position: the window manager may not have
            # reported the last move back yet.
            w, h = self._win.get_size()
            screen = self._win.get_screen()
            x = int(max(0, min(self._pos[0], screen.get_width() - w)))
            y = int(max(0, min(self._pos[1], screen.get_height() - h)))
            self._win.move(x, y)
            self._user_pos = (x, y)
            self._pos = [float(x), float(y)]
            self._last_win_x, self._last_win_y = x, y
            _save_user_anchor(x, y)
        except Exception:
            pass
        return False

    def _speaking_now(self) -> bool:
        """True while a TTS player is audible. Zero IPC: every TTS player
        carries --force-media-title=AI_TTS_BARGE (bridge contract), so a
        process scan is the speech signal. Cached 1s — ticks run at 50ms."""
        import subprocess as _sp
        import time as _t

        now = _t.time()
        if now - self._speak_check_at < 1.0:
            return self._speaking
        self._speak_check_at = now
        try:
            r = _sp.run(["pgrep", "-f", "AI_TTS_BARGE"], capture_output=True, timeout=2)
            self._speaking = r.returncode == 0
        except Exception:
            pass
        return self._speaking

    def _drift_tick(self) -> bool:
        """Single motion authority: one tick composes bob+drift, capped delta."""
        self._state_pulse += 0.12
        self._shake_phase += 0.2

        # Lip-sync gate (2026-11-01): TALKING follows actual speech output,
        # never runs ambient. Only IDLE/WORKING yield; approvals keep focus.
        try:
            speaking = self._speaking_now()
        except Exception:
            speaking = False
        st = self.machine.state
        if speaking and st in (ThootieState.IDLE, ThootieState.WORKING):
            self._pre_talk = st
            self.machine.set_state(ThootieState.TALKING)
            st = ThootieState.TALKING
        elif not speaking and st == ThootieState.TALKING:
            self.machine.set_state(self._pre_talk)
            st = self._pre_talk
            self._jaw = 0.0

        bob_x, bob_y, base_tilt, base_scale = self._living_idle.tick()

        st = self.machine.state
        if st != ThootieState.TALKING:
            self._jaw = 0.0
        tilt_mod = 0.0
        scale_mod = 0.0

        if st == ThootieState.IDLE:
            scale_mod = 0.006 * math.sin(self._state_pulse * 0.9)
            tilt_mod = 0.01 * math.sin(self._state_pulse * 0.4)
        elif st == ThootieState.WORKING:
            scale_mod = 0.01 * math.sin(self._state_pulse * 1.2)
            tilt_mod = 0.02 * math.sin(self._state_pulse * 0.5)
            bob_y *= 1.05
        elif st == ThootieState.TALKING:
            # Lip-sync: syllable-rate jaw (~4Hz) + slight lean-in. Only runs
            # while the TTS player lives (see gate above) — never ambient.
            self._jaw = 0.07 * abs(math.sin(self._state_pulse * 2.1))
            scale_mod = 0.008 * math.sin(self._state_pulse * 1.1)
            tilt_mod = 0.03
        elif st == ThootieState.SORTING:
            tilt_mod = 0.03 * math.sin(self._state_pulse * 0.5)
            scale_mod = 0.008 * math.sin(self._state_pulse * 0.4)
        elif st == ThootieState.APPROVAL_INCOMING:
            scale_mod = 0.02 * abs(math.sin(self._state_pulse * 1.5))
            tilt_mod = 0.015 * math.sin(self._state_pulse * 1.0)
        elif st == ThootieState.APPROVAL_PRESENTED:
            scale_mod = 0.01 * math.sin(self._state_pulse * 0.8)
            tilt_mod = 0.01 * math.sin(self._state_pulse * 0.5)
        elif st == ThootieState.EDIT:
            tilt_mod = 0.02 * math.sin(self._state_pulse * 1.2)
            scale_mod = 0.01 * math.sin(self._state_pulse * 1.5)

        if self._spawn_remaining > 0:
            self._spawn_remaining -= 1
            self._spawn_progress = 1.0 - (self._spawn_remaining / self.SPAWN_DURATION)
            t = self._spawn_progress
            smooth = t * t * (3 - 2 * t)
            cur_w = int(self.IDLE_SIZE + (self._aw - self.IDLE_SIZE) * smooth)
            cur_h = int(self.IDLE_SIZE + (self._ah - self.IDLE_SIZE) * smooth)
            if self._active:
                self._win.resize(cur_w, cur_h)
                self._clamp_on_screen(cur_w, cur_h)
            scale_mod += 0.03 * math.sin(smooth * math.pi)
            if self._spawn_remaining == 0:
                self._spawn_progress = 1.0
                if self._active:
                    self._win.resize(self._aw, self._ah)
        else:
            self._spawn_progress = 1.0

        # Subtle flourishes: no spin, tiny scale/tilt only
        sx = sy = 0.0
        if self._shake_remaining > 0:
            self._shake_remaining -= 1
            sx = math.sin(self._shake_phase * 8.0) * self.SHAKE_AMP * 0.5
            sy = math.cos(self._shake_phase * 6.0) * self.SHAKE_AMP * 0.5
            tilt_mod += 0.02 * math.sin(self._shake_phase * 1.5)
            if self._shake_remaining == 0:
                sx = sy = 0.0

        if self._flourish_remaining > 0:
            self._flourish_remaining -= 1
            t = 1.0 - self._flourish_remaining / self.FLOURISH_DURATION
            # subtle: small scale bump, zero spin
            self._avatar_scale = (
                1.0 + 0.08 * math.sin(t * math.pi) + scale_mod + (base_scale - 1.0)
            )
            self._avatar_angle = base_tilt + tilt_mod
            if self._flourish_remaining == 0:
                self._avatar_scale = base_scale + scale_mod
                self._avatar_angle = base_tilt + tilt_mod
        else:
            self._avatar_scale = base_scale + scale_mod
            self._avatar_angle = base_tilt + tilt_mod

        # While the operator is holding it, the pointer alone places the window.
        if self._drag:
            self._avatar.queue_draw()
            return True

        # --- ONE motion authority: compose final desired position, then cap delta ---
        base_x, base_y = _resolve_base(
            self._user_pos, self._waypoint_px(self._waypoint_index)
        )
        if self.machine.state in (
            ThootieState.APPROVAL_INCOMING,
            ThootieState.APPROVAL_PRESENTED,
            ThootieState.EDIT,
        ):
            des_x, des_y = self._pos[0], self._pos[1]
        elif PATROL_ENABLED and not self._active:
            tx, ty = self._waypoint_px(self._target_index)
            nx, ny = drift_step((self._pos[0], self._pos[1]), (tx, ty), 0.004)
            self._pos = [nx, ny]
            des_x = nx + bob_x + sx
            des_y = ny + bob_y + sy
        else:
            # The window holds still so it can be grabbed; the face does the
            # breathing. Only a denial shake moves it.
            des_x = base_x + sx
            des_y = base_y + sy
            self._pos = [base_x, base_y]

        # Cap total displacement per tick to few px
        if not hasattr(self, "_last_win_x"):
            self._last_win_x, self._last_win_y = des_x, des_y
        dx = des_x - self._last_win_x
        dy = des_y - self._last_win_y
        cap = self.MAX_DISP_PER_TICK
        if abs(dx) > cap:
            des_x = self._last_win_x + math.copysign(cap, dx)
        if abs(dy) > cap:
            des_y = self._last_win_y + math.copysign(cap, dy)
        self._last_win_x, self._last_win_y = des_x, des_y

        self._win.move(int(des_x), int(des_y))
        self._avatar.queue_draw()
        return True

    def current_corner(self) -> str:
        names = ["top-left", "bottom-left", "bottom-right"]
        return names[self._waypoint_index % len(names)]

    def current_position(self) -> tuple[int, int]:
        return (int(self._pos[0]), int(self._pos[1]))

    def run(self) -> None:
        self.show()
        Gtk.main()


_singleton_overlay: ThootieOverlay | None = None


def get_overlay(agent: str = "ninja", waypoint_index: int = 0) -> ThootieOverlay | None:
    global _singleton_overlay
    if not _GTK_AVAILABLE:
        return None
    if _singleton_overlay is None:
        try:
            _singleton_overlay = ThootieOverlay(
                waypoint_index=waypoint_index, agent=agent
            )
        except RuntimeError:
            return None
    return _singleton_overlay


def show_avatar(agent: str, card: dict | str, waypoint_index: int = 0) -> None:
    overlay = get_overlay(agent=agent, waypoint_index=waypoint_index)
    if overlay is None:
        return
    overlay.set_agent(agent)
    if isinstance(card, dict):
        from ninja.card_box import render_card_text

        text = render_card_text(card)
    else:
        text = str(card)
    # Show the text EXACTLY as given (review round 4, item 2): this path carries
    # run and approval cards too, and a command or path being approved must never
    # be re-flowed. Only the avatar's "Done" answer card asks for prose spacing.
    overlay.set_card_text(text)
    overlay._set_active(True)
    overlay.machine.set_state(ThootieState.WORKING, StatePayload(action_kind="run"))
    if not overlay._win.get_visible():
        overlay.show()


def park_idle() -> None:
    global _singleton_overlay
    if _singleton_overlay is not None:
        _singleton_overlay.park_idle()


def _demo() -> None:
    overlay = ThootieOverlay(waypoint_index=0)
    actions = ["camera", "typewriter", "terminal"]

    def cycle():
        states = list(ThootieState)
        idx = states.index(overlay.machine.state)
        overlay.machine.set_state(
            states[(idx + 1) % len(states)],
            StatePayload(action_kind=actions[idx % len(actions)]),
        )
        return True

    from gi.repository import GLib

    GLib.timeout_add(2000, cycle)
    overlay.run()


if __name__ == "__main__":
    _demo()
