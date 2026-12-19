"""Shift+Tab must change the mode at once, not wait behind a running turn."""

import threading

from sensei_tui import SenseiApp


def _wait(ev):
    assert ev.wait(2), "mode switch never ran"


def test_cycle_runs_registered_handler_and_skips_the_submit_queue():
    app = SenseiApp()
    app._mode = "plan"
    submitted = []
    app._on_submit = submitted.append
    got, done = [], threading.Event()
    app._mode_now = lambda name: (got.append(name), done.set())
    assert app._cycle_mode() == "review"
    _wait(done)
    assert got == ["review"]
    assert submitted == []  # nothing went into the typed-text queue


def test_cycle_order_plan_review_auto_plan():
    app = SenseiApp()
    seen = []
    app._mode_now = lambda name: seen.append(name)
    out = []
    for mode in ("plan", "review", "auto"):
        app._mode = mode
        out.append(app._cycle_mode())
    assert out == ["review", "auto", "plan"]


def test_without_handler_falls_back_to_typed_mode_command():
    app = SenseiApp()
    app._mode = "auto"
    done, got = threading.Event(), []
    app._on_submit = lambda t: (got.append(t), done.set())
    app._safe_dispatch = lambda t: (got.append(t), done.set())
    assert app._cycle_mode() == "plan"
    _wait(done)
    assert got == ["mode plan"]
