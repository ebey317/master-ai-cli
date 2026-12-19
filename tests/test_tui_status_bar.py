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
