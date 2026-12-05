"""Dragging the run card: the animation tick must never pull it out of the hand."""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ninja import state_machine as sm  # noqa: E402

pytestmark = pytest.mark.skipif(not sm._GTK_AVAILABLE, reason="needs GTK3")


class _Window:
    def __init__(self):
        self.at = (0, 0)

    def move(self, x, y):
        self.at = (x, y)

    def get_position(self):
        return self.at

    def get_size(self):
        return (400, 280)

    def get_screen(self):
        return types.SimpleNamespace(get_width=lambda: 1440, get_height=lambda: 900)


def _overlay():
    card = sm.ThootieOverlay.__new__(sm.ThootieOverlay)
    card._win = _Window()
    card._avatar = types.SimpleNamespace(queue_draw=lambda: None)
    card.machine = types.SimpleNamespace(state=sm.ThootieState.IDLE)
    card._living_idle = sm.LivingIdle()
    card._speaking_now = lambda: False
    card._drag, card._user_pos, card._pos = None, (0, 0), [0.0, 0.0]
    card._active = False
    card._waypoint_index = card._target_index = 0
    card._state_pulse = card._shake_phase = card._jaw = 0.0
    card._spawn_remaining = card._shake_remaining = card._flourish_remaining = 0
    card._spawn_progress = 1.0
    return card


def _event(x, y):
    return types.SimpleNamespace(button=1, x_root=x, y_root=y)


def test_card_follows_the_hand_and_stays_where_dropped(monkeypatch):
    saved = []
    monkeypatch.setattr(sm, "_save_user_anchor", lambda x, y: saved.append((x, y)))
    card = _overlay()
    card._drift_tick()
    card._on_drag_begin(None, _event(10, 10))
    card._on_drag_motion(None, _event(610, 410))
    card._drift_tick()  # tick lands in the middle of the drag
    assert card._win.at == (600, 400)
    card._on_drag_end(None, _event(610, 410))
    for _ in range(20):
        card._drift_tick()
        assert card._win.at == (600, 400)
    assert saved == [(600, 400)]
