"""headless_browser — Sensei's own browser, no Chrome extension needed.

2026-12-13. Operator rule (non-negotiable #2): the stack must keep full
browser ability WITHOUT the Chrome extension; if the extension goes away,
browsing does not. Before this, every BROWSER_* directive went through the
extension, so with Chrome closed Sensei could not open a page at all.

This drives the installed Google Chrome headless through Playwright (no
bundled browser download, no extension). One browser and one active page
are kept alive between directives — so BROWSER_NAV then BROWSER_READ_PAGE
then BROWSER_CLICK act on the same page, the way they do in the extension —
and the browser shuts itself down after IDLE_SHUTDOWN_S of no use, so it
doesn't sit on RAM.

Playwright's sync API must be called from the thread that started it, and
Sensei dispatches from several threads, so every call is handed to ONE
worker thread through a queue.

Results are plain dicts shaped like the extension's: success carries data,
failure carries {"error": "..."}.

The profile lives in ~/.master_ai_headless_profile — separate from the
operator's real Chrome profile (it is never touched), so sites start
logged-out here.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

PROFILE_DIR = Path.home() / ".master_ai_headless_profile"
SHOTS_DIR = Path.home() / ".master_ai_screens"
IDLE_SHUTDOWN_S = 600.0
NAV_TIMEOUT_MS = 30000
ACTION_TIMEOUT_MS = 10000
TEXT_CAP = 6000
VIEWPORT: Any = {"width": 1280, "height": 800}

# Steps that change what the page looks like: after each, a viewport frame
# is captured for the in-thread browser box (browser_box.py).
FRAME_KINDS = frozenset(
    {
        "BROWSER_NAV",
        "BROWSER_TAB_CREATE",
        "BROWSER_CLICK",
        "BROWSER_DOUBLE_CLICK",
        "BROWSER_FILL",
        "BROWSER_SCROLL",
        "BROWSER_RESIZE_WINDOW",
    }
)
KEEP_FRAMES = 40

# The newest frame: {"png": bytes, "path": str, "url": str, "title": str,
# "ts": float}, or empty. Written on the worker thread, read by Sensei.
LAST_FRAME: dict[str, Any] = {}


def _capture_frame(page: Any) -> None:
    """Grab the viewport, keep it in LAST_FRAME, save it to disk (only the
    newest KEEP_FRAMES are kept). Never raises: a missed frame must not
    fail the step it was taken after."""
    try:
        png = page.screenshot(type="png")
        SHOTS_DIR.mkdir(parents=True, exist_ok=True)
        path = (
            SHOTS_DIR
            / f"live_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.png"
        )
        path.write_bytes(png)
        LAST_FRAME.clear()
        LAST_FRAME.update(
            png=png, path=str(path), url=page.url, title=page.title(), ts=time.time()
        )
        for old in sorted(SHOTS_DIR.glob("live_*.png"))[:-KEEP_FRAMES]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def take_frame() -> dict[str, Any]:
    """Hand over the newest frame once (empty if none since last time), so
    a step that didn't change the page doesn't redraw an old box."""
    frame = dict(LAST_FRAME)
    LAST_FRAME.clear()
    return frame


SUPPORTED = frozenset(
    {
        "BROWSER_NAV",
        "BROWSER_TAB_CREATE",
        "BROWSER_READ_PAGE",
        "BROWSER_OBSERVE",
        "BROWSER_READ",
        "BROWSER_CLICK",
        "BROWSER_DOUBLE_CLICK",
        "BROWSER_FILL",
        "BROWSER_SCREENSHOT",
        "BROWSER_SCROLL",
        "BROWSER_WAIT",
        "BROWSER_FIND",
        "BROWSER_JS",
        "BROWSER_CONSOLE",
        "BROWSER_RESIZE_WINDOW",
    }
)


def available() -> tuple[bool, str]:
    """Can a headless browser start here? (cheap: no launch)."""
    try:
        import playwright  # noqa: F401
    except Exception:
        return False, "Python Playwright isn't installed (pip install playwright)"
    for exe in ("/usr/bin/google-chrome", "/opt/google/chrome/chrome"):
        if os.path.exists(exe):
            return True, "headless Chrome via Playwright"
    return False, "Google Chrome isn't installed (/usr/bin/google-chrome)"


class _Worker:
    """Owns Playwright on one thread; everything else talks to it by queue."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_used = 0.0

    def submit(self, kind: str, target: str, value: str, timeout: float) -> dict:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._loop, name="sensei-headless", daemon=True
                )
                self._thread.start()
        box: dict = {}
        done = threading.Event()
        self._jobs.put((kind, target, value, box, done))
        if not done.wait(timeout):
            return {"error": f"headless browser didn't finish {kind} in {timeout:.0f}s"}
        return box.get("result") or {"error": "headless browser returned nothing"}

    def _loop(self) -> None:
        from playwright.sync_api import sync_playwright

        pw: Any = None
        ctx: Any = None
        page: Any = None
        console: list[str] = []

        def ensure() -> Any:
            nonlocal pw, ctx, page
            if ctx is None:
                PROFILE_DIR.mkdir(parents=True, exist_ok=True)
                pw = sync_playwright().start()
                try:
                    ctx = pw.chromium.launch_persistent_context(
                        str(PROFILE_DIR),
                        channel="chrome",
                        headless=True,
                        viewport=VIEWPORT,
                    )
                except Exception as e:
                    # Another Sensei (a second aoe session) already holds
                    # the shared profile -- Chrome allows one process per
                    # profile. Use a private, throwaway one rather than fail.
                    if "ProcessSingleton" not in str(e):
                        raise
                    browser = pw.chromium.launch(channel="chrome", headless=True)
                    ctx = browser.new_context(viewport=VIEWPORT)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                _watch_console(page)
            return page

        def _watch_console(pg: Any) -> None:
            pg.on(
                "console",
                lambda m: console.append(f"[{m.type}] {m.text}"[:300]),
            )

        def shutdown() -> None:
            nonlocal pw, ctx, page
            for stop in (
                ctx.close if ctx is not None else None,
                pw.stop if pw is not None else None,
            ):
                try:
                    if stop is not None:
                        stop()
                except Exception:
                    pass
            pw = ctx = page = None

        while True:
            try:
                job = self._jobs.get(timeout=30)
            except queue.Empty:
                if ctx is not None and time.time() - self.last_used > IDLE_SHUTDOWN_S:
                    shutdown()
                continue
            kind, target, value, box, done = job
            self.last_used = time.time()
            try:
                if kind == "BROWSER_TAB_CREATE":
                    ensure()
                    page = ctx.new_page()
                    _watch_console(page)
                    kind = "BROWSER_NAV"
                box["result"] = _do(ensure(), kind, target, value, console)
                if kind in FRAME_KINDS and "error" not in box["result"]:
                    _capture_frame(page)
            except Exception as e:
                msg = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                box["result"] = {"error": f"{type(e).__name__}: {msg}"}
                if "closed" in msg.lower() or "crash" in msg.lower():
                    shutdown()  # next call starts fresh
            finally:
                self.last_used = time.time()
                done.set()


def _page_summary(page: Any) -> dict:
    text = (
        page.inner_text("body", timeout=ACTION_TIMEOUT_MS)
        if page.url != "about:blank"
        else ""
    )
    text = " ".join(text.split())
    links = page.eval_on_selector_all(
        "a[href]",
        "els => els.slice(0, 25).map(e => ({text: (e.innerText||'').trim().slice(0,80), href: e.href}))",
    )
    inputs = page.eval_on_selector_all(
        "input, textarea, select, button",
        """els => els.slice(0, 25).map(e => ({
            tag: e.tagName.toLowerCase(), type: e.type || '', name: e.name || '',
            id: e.id || '', label: (e.labels && e.labels[0] ? e.labels[0].innerText : (e.placeholder || e.innerText || '')).trim().slice(0,60)
        }))""",
    )
    return {
        "url": page.url,
        "title": page.title(),
        "text": text[:TEXT_CAP] + (" […]" if len(text) > TEXT_CAP else ""),
        "links": links,
        "controls": inputs,
    }


def _missing(page: Any, sel: str) -> dict | None:
    """Answer at once when a selector matches nothing, instead of waiting
    out ACTION_TIMEOUT_MS on an element that will never appear."""
    if page.locator(sel).count() == 0:
        return {
            "error": f"no element matches {sel!r} on {page.url}",
            "hint": "use BROWSER_READ_PAGE or BROWSER_FIND to see what's there",
        }
    return None


def _do(page: Any, kind: str, target: str, value: str, console: list[str]) -> dict:
    t = (target or "").strip()
    if kind in ("BROWSER_CLICK", "BROWSER_DOUBLE_CLICK", "BROWSER_FILL") or (
        kind == "BROWSER_READ" and t not in ("", "main")
    ):
        miss = _missing(page, t)
        if miss:
            return miss
    if kind == "BROWSER_NAV":
        url = t if "://" in t or t.startswith(("data:", "about:")) else f"https://{t}"
        page.goto(url, timeout=NAV_TIMEOUT_MS, wait_until="domcontentloaded")
        return {"ok": True, "via": "headless", **_page_summary(page)}
    if kind in ("BROWSER_READ_PAGE", "BROWSER_OBSERVE"):
        return {"ok": True, "via": "headless", **_page_summary(page)}
    if kind == "BROWSER_READ":
        sel = "main" if t in ("", "main") else t
        loc = page.locator(sel)
        if sel == "main" and loc.count() == 0:
            loc = page.locator("body")
        text = " ".join(loc.first.inner_text(timeout=ACTION_TIMEOUT_MS).split())
        return {"ok": True, "via": "headless", "selector": sel, "text": text[:TEXT_CAP]}
    if kind == "BROWSER_CLICK":
        page.locator(t).first.click(timeout=ACTION_TIMEOUT_MS)
        page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
        return {
            "ok": True,
            "via": "headless",
            "clicked": t,
            "url": page.url,
            "title": page.title(),
        }
    if kind == "BROWSER_DOUBLE_CLICK":
        page.locator(t).first.dblclick(timeout=ACTION_TIMEOUT_MS)
        return {"ok": True, "via": "headless", "double_clicked": t, "url": page.url}
    if kind == "BROWSER_FILL":
        page.locator(t).first.fill(value or "", timeout=ACTION_TIMEOUT_MS)
        return {"ok": True, "via": "headless", "filled": t}
    if kind == "BROWSER_SCREENSHOT":
        SHOTS_DIR.mkdir(parents=True, exist_ok=True)
        path = SHOTS_DIR / f"headless_{time.strftime('%Y%m%d_%H%M%S')}.png"
        page.screenshot(path=str(path), full_page=t.lower() == "fullpage")
        return {"ok": True, "via": "headless", "path": str(path), "url": page.url}
    if kind == "BROWSER_SCROLL":
        js = {
            "top": "window.scrollTo(0, 0)",
            "bottom": "window.scrollTo(0, document.body.scrollHeight)",
            "up": "window.scrollBy(0, -window.innerHeight * 0.8)",
            "down": "window.scrollBy(0, window.innerHeight * 0.8)",
        }.get(t.lower())
        if js is None:
            try:
                js = f"window.scrollBy(0, {int(t)})"
            except ValueError:
                return {
                    "error": f"scroll needs up/down/top/bottom or a number, got {t!r}"
                }
        page.evaluate(js)
        return {
            "ok": True,
            "via": "headless",
            "scrollY": page.evaluate("window.scrollY"),
        }
    if kind == "BROWSER_WAIT":
        try:
            ms = max(0, min(int(t or "1000"), 30000))
        except ValueError:
            ms = 1000
        page.wait_for_timeout(ms)
        return {"ok": True, "via": "headless", "waited_ms": ms}
    if kind == "BROWSER_FIND":
        loc = page.get_by_text(t, exact=False)
        n = loc.count()
        found = [
            " ".join(loc.nth(i).inner_text(timeout=ACTION_TIMEOUT_MS).split())[:100]
            for i in range(min(n, 10))
        ]
        return {
            "ok": True,
            "via": "headless",
            "matches": n,
            "texts": found,
            "selector_hint": f"text={t}" if n else "",
        }
    if kind == "BROWSER_JS":
        return {"ok": True, "via": "headless", "value": page.evaluate(t)}
    if kind == "BROWSER_CONSOLE":
        want = t.lower()
        lines = [c for c in console if want in ("", "all") or c.startswith(f"[{want}")]
        return {"ok": True, "via": "headless", "console": lines[-40:]}
    if kind == "BROWSER_RESIZE_WINDOW":
        w, _, h = t.lower().partition("x")
        page.set_viewport_size(
            {
                "width": max(320, min(int(w), 4096)),
                "height": max(320, min(int(h), 4096)),
            }
        )
        return {"ok": True, "via": "headless", "viewport": page.viewport_size}
    return {"error": f"{kind} isn't available in the headless browser"}


_WORKER = _Worker()


def run(kind: str, target: Any = "", value: Any = "", timeout: float = 60.0) -> dict:
    """Run one BROWSER_* action headless. Never raises."""
    if kind not in SUPPORTED:
        return {"error": f"{kind} isn't available in the headless browser"}
    ok, why = available()
    if not ok:
        return {"error": why}
    return _WORKER.submit(kind, str(target or ""), str(value or ""), timeout)
