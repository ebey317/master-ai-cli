"""Extension-free browser backend for the Sensei MCP tools (2026-12-14).

Standing rule: the browser stack must keep working if the Chrome extension
is gone or broken. Every sensei_mcp_server tool used to go through the
extension's queue, so with no extension listening, every browser tool timed
out. This module runs the same actions over the Chrome DevTools Protocol via
Playwright, in its own visible Chrome window with a dedicated profile
(~/.sensei_browser): Chrome refuses remote debugging on the everyday
profile, so log-ins made in that window persist there, separately.

dispatch(kind, payload) takes the same {"target": ...} payloads the
extension gets and returns {"ok": bool, "result": {...}, "backend": "cdp"}.
Single-threaded on purpose: the MCP server is a one-thread stdio loop, which
is exactly what Playwright's sync API needs.
"""

from __future__ import annotations

import base64
import os
import re
import time
from pathlib import Path
from typing import Any

PROFILE_DIR = Path(
    os.environ.get("SENSEI_CDP_PROFILE", str(Path.home() / ".sensei_browser"))
)
HEADLESS = os.environ.get("SENSEI_CDP_HEADLESS", "") == "1"
ACTION_TIMEOUT_MS = 10_000
_LOG_KEEP = 300

_pw: Any = None
_ctx: Any = None
_ids: dict[int, Any] = {}  # our stable tab id -> Page
_next_id = 1
_current: int | None = None
_console: dict[int, list[dict]] = {}
_network: dict[int, list[dict]] = {}


# ── browser lifecycle ───────────────────────────────────────────────────────
def _mark_closed(*_: Any) -> None:
    """The window/context went away: forget it so the next call reopens one."""
    global _ctx, _current
    _ctx = None
    _ids.clear()
    _current = None


def _start() -> None:
    # 2026-12-19: `_ctx.pages` is a cached list -- it does NOT raise after the
    # browser closes, so a dead context was reused forever and every tool
    # answered "TargetClosedError: ... browser has been closed" until the MCP
    # server restarted. The context's own "close" event now clears it.
    global _pw, _ctx
    if _ctx is not None:
        return
    from playwright.sync_api import sync_playwright

    if _pw is None:
        _pw = sync_playwright().start()
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "headless": HEADLESS,
        "viewport": None,  # follow the real window size
        "args": ["--no-first-run", "--no-default-browser-check"],
    }
    try:  # the installed Google Chrome first (codecs, looks like his browser)
        _ctx = _pw.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel="chrome", **kwargs
        )
    except Exception:
        _ctx = _pw.chromium.launch_persistent_context(str(PROFILE_DIR), **kwargs)
    _ctx.set_default_timeout(ACTION_TIMEOUT_MS)
    _ctx.on("page", _adopt)
    _ctx.on("close", _mark_closed)
    _ids.clear()
    for p in _ctx.pages:
        _adopt(p)


def _adopt(page: Any) -> int:
    global _next_id, _current
    for tid, p in _ids.items():
        if p is page:
            return tid
    tid = _next_id
    _next_id += 1
    _ids[tid] = page
    _console[tid] = []
    _network[tid] = []

    def on_console(msg: Any) -> None:
        _console[tid].append({"type": msg.type, "text": msg.text, "ts": time.time()})
        del _console[tid][:-_LOG_KEEP]

    def on_response(resp: Any) -> None:
        req = resp.request
        _network[tid].append(
            {"url": resp.url, "method": req.method, "status": resp.status,
             "type": req.resource_type, "ts": time.time()}
        )
        del _network[tid][:-_LOG_KEEP]

    page.on("console", on_console)
    page.on("pageerror", lambda e: on_console(type("E", (), {"type": "error", "text": str(e)})()))
    page.on("response", on_response)
    page.on("close", lambda *_: _forget(tid))
    _current = tid
    return tid


def _forget(tid: int) -> None:
    global _current
    _ids.pop(tid, None)
    if _current == tid:
        _current = max(_ids) if _ids else None


def _page() -> Any:
    _start()
    if _current in _ids:
        return _ids[_current]
    return _ids[_adopt(_ctx.new_page())]


def close() -> None:
    """Shut the window and Playwright down (tests, clean exit)."""
    global _ctx, _pw, _current
    for obj in (_ctx, _pw):
        try:
            if obj is _ctx and obj:
                obj.close()
            elif obj:
                obj.stop()
        except Exception:
            pass
    _ctx = _pw = None
    _ids.clear()
    _current = None


# ── finding things on the page ──────────────────────────────────────────────
_CSS_HINT = re.compile(r"^[#.\[]|^[a-z]+[#.\[:>]|^(?:xpath|css|text)=|^//")


def _locate(page: Any, what: str) -> Any:
    """CSS/XPath when it looks like one; otherwise the way a person would
    describe it: a button or link name, a field label, placeholder, then text."""
    what = what.strip()
    if _CSS_HINT.search(what):
        loc = page.locator(what)
        if loc.count():
            return loc.first
    candidates = [
        page.get_by_role("button", name=what),
        page.get_by_role("link", name=what),
        page.get_by_label(what),
        page.get_by_placeholder(what),
        page.get_by_role("textbox", name=what),
        page.get_by_role("button", name=re.compile(re.escape(what), re.I)),
        page.get_by_role("link", name=re.compile(re.escape(what), re.I)),
        page.get_by_text(what, exact=True),
        page.get_by_text(what),
    ]
    for loc in candidates:
        try:
            n = loc.count()
        except Exception:
            continue
        for i in range(min(n, 5)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    return el
            except Exception:
                pass
    raise LookupError(f"nothing on the page matches {what!r}")


def _page_text(page: Any, limit: int) -> dict:
    text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    return {"url": page.url, "title": page.title(), "text": text[:limit],
            "truncated": len(text) > limit}


def _tab_id(target: Any) -> int:
    try:
        return int(str(target).strip())
    except ValueError:
        raise LookupError(f"tab id must be a number, got {target!r}") from None


# ── actions ─────────────────────────────────────────────────────────────────
def _run(kind: str, t: Any, payload: dict) -> dict:
    global _current
    if kind == "BROWSER_NAV":
        url = str(t or "about:blank")
        if not re.match(r"^[a-z][a-z0-9+.-]*:", url):
            url = "https://" + url
        if url.startswith(("chrome://", "chrome-extension://")):
            raise PermissionError("chrome:// pages are off-limits")
        page = _page()
        page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        return {"url": page.url, "title": page.title(), "tab_id": _current}
    if kind in ("BROWSER_READ_PAGE", "BROWSER_READ"):
        return _page_text(_page(), 20_000)
    if kind == "BROWSER_READ_PAGE_FULL":
        return _page_text(_page(), 200_000)
    if kind == "BROWSER_SCREENSHOT":
        png = _page().screenshot(type="png")
        return {"dataUrl": "data:image/png;base64," + base64.b64encode(png).decode()}
    if kind == "BROWSER_JS":
        page = _page()
        code = str(t or "")
        try:  # an expression ("document.title")
            val = page.evaluate(f"() => ({code})")
        except Exception:  # statements, with an explicit return if wanted
            val = page.evaluate(f"() => {{ {code} }}")
        return {"result": val}
    if kind in ("BROWSER_CLICK", "BROWSER_DOUBLE_CLICK", "BROWSER_RIGHT_CLICK",
                "BROWSER_TRIPLE_CLICK", "BROWSER_HOVER"):
        el = _locate(_page(), str(t or ""))
        el.scroll_into_view_if_needed()
        if kind == "BROWSER_CLICK":
            el.click()
        elif kind == "BROWSER_DOUBLE_CLICK":
            el.dblclick()
        elif kind == "BROWSER_RIGHT_CLICK":
            el.click(button="right")
        elif kind == "BROWSER_TRIPLE_CLICK":
            el.click(click_count=3)
        else:
            el.hover()
        return {"done": kind.split("_", 1)[1].lower(), "target": t}
    if kind == "BROWSER_FILL":
        el = _locate(_page(), str(t or ""))
        el.fill(str(payload.get("value") or ""))
        return {"filled": t}
    if kind == "BROWSER_KEY":
        _page().keyboard.press(str(t or "Enter"))
        return {"pressed": t}
    if kind == "BROWSER_SCROLL":
        d = str(t or "down").lower()
        dy = {"up": -700, "down": 700, "top": -10**7, "bottom": 10**7}.get(d, 700)
        _page().mouse.wheel(0, dy)
        return {"scrolled": d}
    if kind == "BROWSER_SCROLL_TO":
        _locate(_page(), str(t or "")).scroll_into_view_if_needed()
        return {"scrolled_to": t}
    if kind == "BROWSER_WAIT":
        _page().wait_for_timeout(min(int(float(t or 1000)), 30_000))
        return {"waited_ms": t}
    if kind == "BROWSER_FIND":
        el = _locate(_page(), str(t or ""))
        box = el.bounding_box() or {}
        return {"found": True, "text": (el.inner_text() or "")[:300], "box": box}
    if kind == "BROWSER_GET_DOM":
        sel = str(t or "body")
        return {"html": _page().locator(sel).first.evaluate("e => e.outerHTML")[:100_000]}
    if kind == "BROWSER_TAB_LIST":
        _start()
        return {"tabs": [{"id": i, "url": p.url, "title": p.title(), "active": i == _current}
                         for i, p in _ids.items()]}
    if kind == "BROWSER_TAB_CREATE":
        _start()
        page = _ctx.new_page()
        tid = _adopt(page)
        url = str(t or "")
        if url and url != "about:blank":
            return _run("BROWSER_NAV", url, payload) | {"tab_id": tid}
        return {"tab_id": tid}
    if kind == "BROWSER_TAB_SWITCH":
        _start()
        tid = _tab_id(t)
        if tid not in _ids:
            raise LookupError(f"no tab {tid}")
        _current = tid
        _ids[tid].bring_to_front()
        return {"tab_id": tid, "url": _ids[tid].url}
    if kind == "BROWSER_TAB_CLOSE":
        _start()
        tid = _tab_id(t)
        if tid not in _ids:
            raise LookupError(f"no tab {tid}")
        _ids[tid].close()
        return {"closed": tid}
    if kind == "BROWSER_CONSOLE":
        _page()
        pat = "" if str(t or "all") == "all" else str(t)
        rows = [m for m in _console.get(_current, []) if pat.lower() in m["text"].lower()]
        return {"messages": rows[-100:]}
    if kind == "BROWSER_NETWORK":
        _page()
        pat = "" if str(t or "all") == "all" else str(t)
        rows = [r for r in _network.get(_current, []) if pat in r["url"]]
        return {"requests": rows[-100:]}
    if kind == "BROWSER_RESIZE_WINDOW":
        w, _, h = str(t or "1280x900").partition("x")
        _page().set_viewport_size({"width": int(w), "height": int(h or 900)})
        return {"size": t}
    if kind == "BROWSER_GET_COOKIES":
        _start()
        page = _page()
        return {"cookies": [{k: c.get(k) for k in ("name", "domain", "path", "expires")}
                            for c in _ctx.cookies(page.url)]}  # values withheld
    if kind == "BROWSER_GET_STORAGE":
        which = "sessionStorage" if "session" in str(t or "") else "localStorage"
        return {"keys": _page().evaluate(f"() => Object.keys({which})")}
    if kind == "BROWSER_DRAG":
        page = _page()
        _locate(page, str(t or "")).drag_to(_locate(page, str(payload.get("to") or "")))
        return {"dragged": t, "to": payload.get("to")}
    raise NotImplementedError(f"{kind} is not available without the extension yet")


SUPPORTED = {
    "BROWSER_NAV", "BROWSER_READ_PAGE", "BROWSER_READ", "BROWSER_READ_PAGE_FULL",
    "BROWSER_SCREENSHOT", "BROWSER_JS", "BROWSER_CLICK", "BROWSER_DOUBLE_CLICK",
    "BROWSER_RIGHT_CLICK", "BROWSER_TRIPLE_CLICK", "BROWSER_HOVER", "BROWSER_FILL",
    "BROWSER_KEY", "BROWSER_SCROLL", "BROWSER_SCROLL_TO", "BROWSER_WAIT",
    "BROWSER_FIND", "BROWSER_GET_DOM", "BROWSER_TAB_LIST", "BROWSER_TAB_CREATE",
    "BROWSER_TAB_SWITCH", "BROWSER_TAB_CLOSE", "BROWSER_CONSOLE", "BROWSER_NETWORK",
    "BROWSER_RESIZE_WINDOW", "BROWSER_GET_COOKIES", "BROWSER_GET_STORAGE",
    "BROWSER_DRAG",
}


def _is_closed_error(e: BaseException) -> bool:
    text = f"{type(e).__name__}: {e}"
    return "TargetClosedError" in text or "has been closed" in text


def dispatch(kind: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    for attempt in (1, 2):
        try:
            result = _run(kind, payload.get("target"), payload)
            return {"ok": True, "result": result, "backend": "cdp"}
        except Exception as e:  # report, never raise into the MCP loop
            if attempt == 1 and _is_closed_error(e):
                # The browser died under us (closed window, crash): reopen
                # it once and retry instead of failing every call after.
                _mark_closed()
                continue
            return {"ok": False, "reason": f"{type(e).__name__}: {e}", "backend": "cdp"}
    return {"ok": False, "reason": "unreachable", "backend": "cdp"}
