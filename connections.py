"""connections — what Sensei is wired to, and whether each piece really works.

2026-12-13. Elijah: "I don't know where I can check those. I don't know if
they're connected... I don't know if the headless browser is working."

`check_all()` TRIES every tool (a tiny real search, a real page read, a real
MCP handshake), because "the server says it's healthy" and "it works" were
proven to be different things: the sensei MCP server's own health check
said ok while Chrome was closed and every browser action hung.

`prompt_inventory()` is the cheap, no-network version for the system prompt:
the MCP servers and tool names from the catalog, so the model knows they
exist and how to call them.

No key value is ever printed — only whether one is present.
"""

from __future__ import annotations

import concurrent.futures
import json
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

PROBE_QUERY = "Indianapolis"
PROBE_URL = "https://example.com"
PROBE_TIMEOUT_S = 45.0


@dataclass
class Check:
    group: str  # "Search" | "Read a page" | "Browser" | "Tool servers"
    name: str
    ok: bool | None  # None = not configured (skipped, not broken)
    detail: str
    secs: float = 0.0


def _timed(fn: Callable[[], tuple[bool | None, str]]) -> tuple[bool | None, str, float]:
    t = time.time()
    try:
        ok, detail = fn()
    except Exception as e:  # a probe must never take the report down
        ok, detail = False, f"{type(e).__name__}: {str(e)[:120]}"
    return ok, detail, round(time.time() - t, 1)


def _text_probe(fn: Callable[[], Any], what: str) -> tuple[bool, str]:
    out = fn()
    if out and str(out).strip():
        return True, what
    return False, "answered with nothing"


def _probes(ma: Any) -> list[tuple[str, str, Callable[[], tuple[bool | None, str]]]]:
    keys = getattr(ma, "KEYS", {}) or {}

    def keyed(name: str, fn: Callable[[], tuple[bool, str]]):
        def run() -> tuple[bool | None, str]:
            if not keys.get(name):
                return None, "no key in ~/.master_ai_keys"
            return fn()

        return run

    def tinyfish_search() -> tuple[bool | None, str]:
        import tinyfish_client as tf

        if not tf.has_key():
            return None, "no key"
        block = tf.format_search(tf.search(PROBE_QUERY), max_results=1)
        return (True, "searched") if block else (False, "no results")

    def tinyfish_fetch() -> tuple[bool | None, str]:
        import tinyfish_client as tf

        if not tf.has_key():
            return None, "no key"
        res = tf.fetch_content([PROBE_URL], timeout=40)
        items = [r for r in res.get("results") or [] if (r.get("text") or "").strip()]
        if items:
            return True, "read a page"
        errs = res.get("errors") or []
        return False, str(errs[0])[:120] if errs else "no content"

    def firecrawl() -> tuple[bool | None, str]:
        if not keys.get("firecrawl"):
            return None, "no key"
        text = ma.firecrawl_fetch(PROBE_URL)
        if text:
            return True, "read a page"
        return False, str(getattr(ma, "_LAST_FETCH_ERROR", "") or "failed")[:120]

    def bridge() -> tuple[bool | None, str]:
        url = f"{getattr(ma, '_SENSEI_BRIDGE_URL', 'http://127.0.0.1:8791')}/health"
        with urllib.request.urlopen(url, timeout=3) as r:
            ok = bool(json.loads(r.read()).get("ok"))
        return ok, "bridge up on :8791" if ok else "bridge answered not-ok"

    def chrome() -> tuple[bool | None, str]:
        # Closed Chrome is no longer "broken": BROWSER_* falls back to the
        # headless browser. It's just a path that isn't in use right now.
        if ma._chrome_running():
            return True, "Chrome is open — BROWSER_* uses the extension"
        return None, "Chrome is closed — BROWSER_* uses the headless browser"

    def headless() -> tuple[bool | None, str]:
        import headless_browser

        ok, why = headless_browser.available()
        if not ok:
            return False, why
        res = headless_browser.run("BROWSER_NAV", PROBE_URL, timeout=40)
        if "error" in res:
            return False, str(res["error"])[:120]
        return True, f"opened {PROBE_URL} ({res.get('title') or 'no title'})"

    return [
        ("Search", "TinyFish", tinyfish_search),
        (
            "Search",
            "Google (Serper)",
            keyed(
                "serper",
                lambda: _text_probe(
                    lambda: ma.serper_search(PROBE_QUERY, 1), "searched"
                ),
            ),
        ),
        (
            "Search",
            "Brave",
            keyed(
                "brave",
                lambda: _text_probe(
                    lambda: ma.brave_search(PROBE_QUERY, 1), "searched"
                ),
            ),
        ),
        (
            "Search",
            "Google (Gemini)",
            keyed(
                "gemini",
                lambda: _text_probe(
                    lambda: ma.gemini_grounded_search(PROBE_QUERY), "searched"
                ),
            ),
        ),
        (
            "Search",
            "Wikipedia",
            lambda: _text_probe(lambda: ma.wikipedia_search(PROBE_QUERY), "searched"),
        ),
        (
            "Search",
            "DuckDuckGo",
            lambda: _text_probe(
                lambda: ma.duckduckgo_search(PROBE_QUERY, max_results=1), "searched"
            ),
        ),
        ("Read a page", "TinyFish fetch", tinyfish_fetch),
        ("Read a page", "Firecrawl", firecrawl),
        ("Browser", "Sensei bridge", bridge),
        ("Browser", "Headless browser", headless),
        ("Browser", "Chrome extension", chrome),
    ]


def _mcp_probes() -> list[tuple[str, str, Callable[[], tuple[bool | None, str]]]]:
    try:
        import sensei_mcp_client as mcp
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        return [("Tool servers", "MCP client", lambda: (False, err))]

    def probe(name: str, entry: dict) -> Callable[[], tuple[bool | None, str]]:
        def run() -> tuple[bool | None, str]:
            if not entry.get("enabled"):
                why = "; ".join(entry.get("problems") or []) or "disabled"
                return None, f"turned off ({why})"
            client = mcp.make_client(entry)
            try:
                client.start()
                res = client.probe()
            finally:
                try:
                    client.close()
                except Exception:
                    pass
            tools = res.get("tools") or []
            if res.get("ok") and tools:
                return True, f"{len(tools)} tools"
            return False, str(res.get("error") or "no tools listed")[:120]

        return run

    return [("Tool servers", n, probe(n, e)) for n, e in mcp.list_servers().items()]


def check_all(ma: Any) -> list[Check]:
    """Run every probe in parallel; each is bounded, so one dead service
    can't stall the report."""
    probes = _probes(ma) + _mcp_probes()
    out: list[Check] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [(g, n, pool.submit(_timed, fn)) for g, n, fn in probes]
        for group, name, fut in futs:
            try:
                ok, detail, secs = fut.result(timeout=PROBE_TIMEOUT_S)
            except concurrent.futures.TimeoutError:
                ok, detail, secs = (
                    False,
                    f"no answer in {PROBE_TIMEOUT_S:.0f}s",
                    PROBE_TIMEOUT_S,
                )
            out.append(Check(group, name, ok, detail, secs))
    return out


def history_text(checks: list[Check]) -> str:
    """The report in plain words for the conversation, so a follow-up like
    "which two aren't set up?" can be answered from it (the screen version
    leans on ✅/❌/➖ marks; here each state is spelled out)."""

    def names(state: bool | None) -> str:
        hits = [f"{c.name} ({c.detail})" for c in checks if c.ok is state]
        return "; ".join(hits) if hits else "none"

    return (
        "[CONNECTIONS REPORT — live test just run by the `connections` command]\n"
        f"WORKING: {names(True)}\n"
        f"BROKEN: {names(False)}\n"
        f"NOT SET UP / NOT IN USE: {names(None)}\n"
        "Answer questions about connections from this report. Never read "
        "the keys file to check one — the report already tested them."
    )


def render(checks: list[Check]) -> list[str]:
    """Plain lines (no colour codes) grouped by section: ✅ works,
    ❌ broken, ➖ not set up or not in use."""
    lines: list[str] = []
    group = None
    for c in checks:
        if c.group != group:
            group = c.group
            if lines:
                lines.append("")
            lines.append(group)
        mark = "✅" if c.ok else ("➖" if c.ok is None else "❌")
        secs = f"{c.secs:4.1f}s" if c.ok is not None else "     "
        lines.append(f"  {mark} {c.name:<17} {secs}  {c.detail}")
    working = sum(1 for c in checks if c.ok)
    broken = sum(1 for c in checks if c.ok is False)
    lines.append("")
    lines.append(
        f"{working} working · {broken} broken · {len(checks) - working - broken} not set up or not in use"
    )
    return lines


# Tools that only LOOK — they run without asking. Anything not listed here
# (sending/deleting email, clicking, typing, running commands, writing files,
# reading cookies/storage, and any tool a server adds later) needs the
# operator's yes first. Allowlist, not denylist: a new tool is gated until
# someone decides it's safe.
READ_ONLY_TOOLS: dict[str, frozenset[str]] = {
    "websearch": frozenset({"web_search", "wikipedia_search", "scrape_page"}),
    "email": frozenset(
        {
            "list_accounts",
            "check_inbox",
            "categorize_inbox",
            "read_email",
            "search_inbox",
            "list_folders",
        }
    ),
    "sensei": frozenset(
        {
            "health",
            "read",
            "read_full",
            "search",
            "screenshot",
            "tab_list",
            "console_logs",
            "network_requests",
            "get_dom",
            "get_performance",
            "find",
            "list_client_profiles",
            "shortcuts_list",
            # Navigation and viewing only: opening a page, switching tabs,
            # waiting, scrolling, zooming and resizing change nothing the
            # user has stored. Without these an unattended agent stopped at
            # an approval card on the first step of every page check
            # (2026-12-18, live). click, fill, key_press, js_eval, upload,
            # get_cookies, tab_close and the rest stay gated.
            "browse",
            "tab_create",
            "tab_switch",
            "wait",
            "scroll",
            "scroll_to",
            "zoom",
            "resize_window",
        }
    ),
    "tahuti": frozenset({"cua_screenshot"}),
}


def needs_approval(server: str, tool: str) -> bool:
    """True unless the tool is on the read-only allowlist for its server."""
    return tool not in READ_ONLY_TOOLS.get(server, frozenset())


def prompt_inventory() -> str:
    """System-prompt block: the MCP servers Sensei can call right now and
    their tool names, read from the catalog (no network, no probing)."""
    try:
        import sensei_mcp_client as mcp

        servers = mcp.list_servers()
    except Exception:
        return ""
    rows = []
    for name, entry in sorted(servers.items()):
        if not entry.get("enabled"):
            continue
        tools = entry.get("tool_names") or []
        if tools:
            rows.append(f"  {name}: {', '.join(tools)}")
    if not rows:
        return ""
    return (
        "TOOL SERVERS (MCP) — connected and callable with "
        'MCP_CALL: <server> <tool> {"arg": "value"} on its own line; the '
        "result comes back to you like any tool result. Arguments are one "
        "line of JSON. Read-only tools run at once; anything that sends, "
        "deletes, clicks, types, writes or runs a command asks the user "
        "first — if they say no, it did NOT happen, so never report it as "
        "done.\n" + "\n".join(rows) + "\n"
        "To READ one web page's full text without Chrome: MCP_CALL: websearch "
        'scrape_page {"url": "https://..."}. '
        "The `sensei` server's browser tools drive the user's Chrome, so they "
        "only work while Chrome is open with the Sensei side panel.\n"
        # 2026-12-13, live: asked about Tahuti, Sensei found an unrelated
        # PyPI package of the same name, called it legit, installed it
        # (shadowing the user's own `tahuti` and breaking it), then kept
        # saying "tahuti is not installed" and downgraded mcp to suit it.
        "TAHUTI is the USER'S OWN agent (their project, ~/projects/tahuti; "
        "it runs from ~/ai-controller as the tahuti goal-runner service and "
        "the `tahuti` tool server above). It is not a PyPI package: the "
        "PyPI 'tahuti' is a stranger's unrelated student toolkit — never "
        "install it, never `pip install` anything to 'fix' Tahuti, and "
        "never judge Tahuti by web search results. To check Tahuti, use "
        "its tool server or read its files.\n"
    )
