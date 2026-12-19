"""A closed browser must be reopened, not reused (2026-12-19 TargetClosedError loop)."""
import pytest

pytest.importorskip("playwright.sync_api")

import sensei_cdp


def test_tool_call_after_the_browser_closed_reopens_it(tmp_path, monkeypatch):
    monkeypatch.setattr(sensei_cdp, "HEADLESS", True)
    monkeypatch.setattr(sensei_cdp, "PROFILE_DIR", tmp_path / "profile")
    try:
        first = sensei_cdp.dispatch("BROWSER_NAV", {"target": "about:blank"})
        assert first["ok"], first
        sensei_cdp._ctx.close()  # what a crash or a closed window does
        again = sensei_cdp.dispatch("BROWSER_NAV", {"target": "about:blank"})
        assert again["ok"], again
    finally:
        sensei_cdp.close()
