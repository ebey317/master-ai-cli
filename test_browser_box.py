"""The browser box in the thread (2026-12-13)."""

import io

from PIL import Image
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.utils import get_cwidth

import browser_box
import headless_browser
import master_ai
import sensei_tui

RED, BLUE = (200, 0, 0), (0, 0, 200)


def _png(w=40, h=20):
    """Top half red, bottom half blue."""
    img = Image.new("RGB", (w, h), BLUE)
    img.paste(Image.new("RGB", (w, h // 2), RED), (0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _visible(line):
    return get_cwidth(sensei_tui._ANSI_ESCAPE_RE.sub("", line))


def test_picture_is_exact_width_and_keeps_the_colours():
    rows = browser_box.picture(_png(), 20)
    assert all(_visible(r) == 20 for r in rows)
    assert "38;2;200;0;0" in rows[0]  # top of the image: red
    assert "48;2;0;0;200" in rows[-1]  # bottom of the image: blue


def test_every_box_line_fits_the_panel_so_nothing_rewraps():
    width, indent = 72, "      "
    box = browser_box.render(_png(), "A title", "https://x.y/z", width, indent)
    assert all(_visible(ln) <= width for ln in box.split("\n"))
    # Sensei's own word-wrap leaves the picture untouched
    assert sensei_tui._ansi_word_wrap(box, width) == box


def test_sensei_screen_library_reads_the_colours():
    """prompt_toolkit (Sensei's TUI) must turn the escapes into real
    foreground/background colours, not print them as junk."""
    box = browser_box.render(_png(), "T", "https://x.y", 60)
    styles = " ".join(s for s, _t in to_formatted_text(ANSI(box)))
    assert "#c80000" in styles and "bg:#0000c8" in styles
    text = "".join(t for _s, t in to_formatted_text(ANSI(box)))
    assert "\x1b" not in text and "▀" in text


def test_frame_is_handed_over_once(monkeypatch):
    headless_browser.LAST_FRAME.update(png=b"x", url="u", title="t", path="p", ts=1)
    assert headless_browser.take_frame()["url"] == "u"
    assert headless_browser.take_frame() == {}  # no new step, no redraw


def test_show_box_draws_the_newest_frame(monkeypatch, capsys):
    monkeypatch.setattr(
        headless_browser,
        "take_frame",
        lambda: {
            "png": _png(),
            "title": "AOL",
            "url": "https://aol.com",
            "path": "/tmp/f.png",
        },
    )
    master_ai._show_browser_box()
    out = capsys.readouterr().out
    assert "AOL" in out and "https://aol.com" in out and "file:///tmp/f.png" in out


def test_show_box_is_silent_without_a_frame(monkeypatch, capsys):
    monkeypatch.setattr(headless_browser, "take_frame", lambda: {})
    master_ai._show_browser_box()
    assert capsys.readouterr().out == ""


# ── 2026-12-13 live thread: "try opening up the box now with aol" ──────
def test_the_word_box_no_longer_opens_rhythmbox():
    assert not master_ai._app_name_matches("box", "rhythmbox-device")
    assert (
        master_ai._try_desktop_open_intent("try opening up the box now with aol.")
        is None
    )


def test_real_app_names_still_match():
    assert master_ai._app_name_matches("rhythm", "rhythmbox-device")
    assert master_ai._app_name_matches("fredtv", "Fred TV")
    assert master_ai._app_name_matches("libreoffice writer", "libreoffice-writer")
    assert not master_ai._app_name_matches(
        "savings account", "cinnamon-settings-online-accounts"
    )


def test_browser_mode_headless_uses_headless_even_with_chrome_open(monkeypatch):
    monkeypatch.delenv("MASTER_AI_BROWSER", raising=False)
    master_ai._set_browser_mode("headless")
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: True)
    sent = []
    monkeypatch.setattr(
        headless_browser, "run", lambda k, t, v: sent.append(k) or {"ok": True}
    )
    master_ai._dispatch_browser_action("BROWSER_NAV", "https://aol.com", "")
    assert sent == ["BROWSER_NAV"]
    master_ai._set_browser_mode("auto")
    assert "MASTER_AI_BROWSER" not in __import__("os").environ


def test_browser_mode_chrome_refuses_when_chrome_is_closed(monkeypatch):
    monkeypatch.setenv("MASTER_AI_BROWSER", "chrome")
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: False)

    def must_not_run(*a, **k):
        raise AssertionError("ran an action with Chrome closed in chrome mode")

    monkeypatch.setattr(headless_browser, "run", must_not_run)
    monkeypatch.setattr(master_ai.urllib.request, "urlopen", must_not_run)
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://aol.com", "")
    assert not master_ai._action_ok(res)
    assert "isn't open" in res.data["error"]


def test_browser_mode_rejects_unknown_values(monkeypatch):
    monkeypatch.delenv("MASTER_AI_BROWSER", raising=False)
    assert "usage" in master_ai._set_browser_mode("firefox")
    assert "MASTER_AI_BROWSER" not in __import__("os").environ


# ── Box for the user's own Chrome (extension path) ──────────────────────
def _chrome_bridge(monkeypatch, step_result, shot_result):
    """Fake the extension bridge: queue → result, for the step then the
    screenshot. Records which actions were sent."""
    import json as _json

    sent = []
    results = iter([step_result, shot_result])

    class _R:
        def __init__(self, body):
            self.body = _json.dumps(body).encode()

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/extension/queue"):
            sent.append(_json.loads(req.data)["actions"][0]["kind"])
            return _R({"action_id": f"a{len(sent)}"})
        return _R({"ok": True, "result": next(results)})

    monkeypatch.delenv("MASTER_AI_BROWSER", raising=False)
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: True)
    monkeypatch.setattr(master_ai.urllib.request, "urlopen", urlopen)
    return sent


def test_chrome_step_draws_the_box_from_the_extension_screenshot(
    monkeypatch, capsys, tmp_path
):
    import base64

    monkeypatch.setattr(headless_browser, "SHOTS_DIR", tmp_path)
    data_url = "data:image/png;base64," + base64.b64encode(_png()).decode()
    sent = _chrome_bridge(
        monkeypatch,
        {"ok": True, "navigated": "https://www.aol.com"},
        {"ok": True, "screenshot": "visible_tab_png", "dataUrl": data_url},
    )
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://www.aol.com", "")
    assert master_ai._action_ok(res)
    assert sent == ["BROWSER_NAV", "BROWSER_SCREENSHOT"]
    out = capsys.readouterr().out
    assert "your Chrome" in out and "https://www.aol.com" in out and "▀" in out
    assert "dataUrl" not in str(res)  # the picture never goes to the model


def test_chrome_read_step_takes_no_screenshot(monkeypatch, capsys):
    sent = _chrome_bridge(monkeypatch, {"ok": True, "text": "hi"}, {})
    master_ai._dispatch_browser_action("BROWSER_READ", "main", "")
    assert sent == ["BROWSER_READ"]
    assert "▀" not in capsys.readouterr().out


def test_failed_chrome_screenshot_never_fails_the_step(monkeypatch, capsys):
    _chrome_bridge(
        monkeypatch,
        {"ok": True, "navigated": "https://x.y"},
        {"ok": False, "error": "no active tab"},
    )
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://x.y", "")
    assert master_ai._action_ok(res)
    assert "▀" not in capsys.readouterr().out
