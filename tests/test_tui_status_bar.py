"""Drawing the status bar in TUI mode must not raise (it runs on the input worker thread)."""

import master_ai
import sensei_tui


class _FakeApp:
    def invalidate(self):
        pass


def test_status_bar_paint_in_tui_mode_reaches_the_app_without_raising(monkeypatch):
    app = sensei_tui.SenseiApp.__new__(sensei_tui.SenseiApp)
    app._app = _FakeApp()
    app._status = []
    monkeypatch.setattr(master_ai, "_SENSEI_APP", app)
    master_ai.draw_status_bar([])
    assert app._status, "status fields were not delivered to the TUI"
    assert hasattr(app, "_subagents")


# ── 2026-12-24: idle chores show in the bar while they run ────────────────
def _bar_app(monkeypatch, clock):
    app = sensei_tui.SenseiApp.__new__(sensei_tui.SenseiApp)
    app._app = _FakeApp()
    app._status = [[("mode", "MODE:AUTO")]]
    monkeypatch.setattr(sensei_tui.time, "monotonic", lambda: clock[0])
    return app


def _bar_text(app):
    return "".join(text for _style, text in app._render_status())


def _lit(fragments):
    """Indexes of the characters drawn in the bright band."""
    out, i = [], 0
    for style, text in fragments:
        for _ch in text:
            if sensei_tui.GLOW in style:
                out.append(i)
            i += 1
    return out


def test_the_shimmer_keeps_the_words_and_moves_its_band():
    text = "🥷 tidying the chat…"
    early = sensei_tui.shimmer_fragments(text, 0.5)
    later = sensei_tui.shimmer_fragments(text, 1.0)
    assert "".join(t for _s, t in early) == text == "".join(t for _s, t in later)
    assert 0 < len(_lit(early)) <= sensei_tui.SHIMMER_BAND
    assert _lit(early) != _lit(later)  # the band moved between redraws
    assert sensei_tui.shimmer_fragments("", 1.0) == []


def test_a_chore_shows_in_the_bar_while_it_runs_and_a_moment_after(monkeypatch):
    clock = [100.0]
    app = _bar_app(monkeypatch, clock)
    assert "tidying" not in _bar_text(app)
    app.set_activity("tidying the chat")
    assert "🥷 tidying the chat…" in _bar_text(app)
    assert "MODE:AUTO" in _bar_text(app)  # the usual fields stay
    clock[0] += 0.2
    app.set_activity(None)  # it finished almost at once
    assert "tidying the chat" in _bar_text(app)  # still seen, not a blink
    clock[0] += sensei_tui.ACTIVITY_MIN_S
    assert "tidying the chat" not in _bar_text(app)
    assert "MODE:AUTO" in _bar_text(app)


def test_a_long_chore_clears_as_soon_as_it_ends(monkeypatch):
    clock = [0.0]
    app = _bar_app(monkeypatch, clock)
    app.set_activity("drafting skills")
    clock[0] += 60.0
    assert "drafting skills" in _bar_text(app)
    app.set_activity(None)
    assert "drafting skills" not in _bar_text(app)


def test_a_screen_made_without_setup_still_draws_the_bar(monkeypatch):
    app = sensei_tui.SenseiApp.__new__(sensei_tui.SenseiApp)
    app._app = _FakeApp()
    app._status = [[("mode", "MODE:AUTO")]]
    assert "MODE:AUTO" in _bar_text(app)  # no _activity field at all
