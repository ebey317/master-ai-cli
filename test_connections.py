"""2026-12-13: Sensei's connections — live report, MCP approval gate,
page reading without fake-content errors, Serper key mapping, and the
browser refusing fast when Chrome is closed."""

import types
import urllib.request

import pytest

import connections
import dispatch
import headless_browser
import keychain_kv
import master_ai
import sensei_mcp_client
import tinyfish_client


# ── MCP approval gate ────────────────────────────────────────────────────
def test_tools_that_change_things_need_approval():
    for server, tool in [
        ("email", "send_email"),
        ("email", "delete_email"),
        ("email", "move_to_trash"),
        ("tahuti", "cua_run_command"),
        ("tahuti", "cua_type_text"),
        ("sensei", "run"),
        ("sensei", "click"),
        ("sensei", "write_file"),
        ("sensei", "get_cookies"),
        ("sensei", "fill"),
        ("sensei", "key_press"),
        ("sensei", "js_eval"),
        ("sensei", "upload_file"),
        ("sensei", "tab_close"),
        ("brand_new_server", "anything"),
    ]:
        assert connections.needs_approval(server, tool), (server, tool)


def test_read_only_tools_run_without_asking():
    for server, tool in [
        ("websearch", "scrape_page"),
        ("email", "check_inbox"),
        ("sensei", "tab_list"),
        ("sensei", "browse"),
        ("sensei", "tab_create"),
        ("sensei", "scroll"),
        ("tahuti", "cua_screenshot"),
    ]:
        assert not connections.needs_approval(server, tool), (server, tool)


def _fake_mcp(monkeypatch, approve):
    calls = []
    monkeypatch.setattr(
        sensei_mcp_client,
        "call_tool",
        lambda s, t, a=None: calls.append((s, t)) or {"ok": True, "result": "done"},
    )
    asked = []
    monkeypatch.setattr(
        master_ai,
        "confirm_mcp_call",
        lambda s, t, a: asked.append((s, t)) or approve,
    )
    return calls, asked


def test_declined_send_email_never_runs_and_model_is_told(monkeypatch):
    calls, asked = _fake_mcp(monkeypatch, approve=False)
    history = []
    dispatch._run_mcp_call_spec('email send_email {"to": "x@y.z"}', history)
    assert asked == [("email", "send_email")]
    assert calls == []
    assert "did not run" in history[-1]["content"]
    assert "Do not report this step as done" in history[-1]["content"]


def test_approved_call_runs(monkeypatch):
    calls, _asked = _fake_mcp(monkeypatch, approve=True)
    history = []
    dispatch._run_mcp_call_spec('email send_email {"to": "x@y.z"}', history)
    assert calls == [("email", "send_email")]


def test_read_only_call_runs_without_asking(monkeypatch):
    calls, asked = _fake_mcp(monkeypatch, approve=False)
    dispatch._run_mcp_call_spec('websearch scrape_page {"url": "https://a.b"}', [])
    assert asked == []
    assert calls == [("websearch", "scrape_page")]


def test_prompt_inventory_names_servers_and_the_call_syntax(monkeypatch):
    monkeypatch.setattr(
        sensei_mcp_client,
        "list_servers",
        lambda: {
            "websearch": {"enabled": True, "tool_names": ["web_search", "scrape_page"]},
            "off": {"enabled": False, "tool_names": ["x"]},
        },
    )
    block = connections.prompt_inventory()
    assert "websearch: web_search, scrape_page" in block
    assert "MCP_CALL:" in block
    assert "off:" not in block  # disabled servers aren't offered


# ── Live report ─────────────────────────────────────────────────────────
def test_report_marks_working_broken_and_unconfigured(monkeypatch):
    monkeypatch.setattr(connections, "_mcp_probes", lambda: [])
    monkeypatch.setattr(tinyfish_client, "has_key", lambda: False)
    monkeypatch.setattr(
        headless_browser, "available", lambda: (False, "Chrome isn't installed")
    )

    def boom(*a, **k):
        raise TimeoutError("dead")

    fake = types.SimpleNamespace(
        KEYS={"serper": "k"},  # serper set; brave/gemini/firecrawl not
        serper_search=lambda q, n: "• result",
        brave_search=boom,
        gemini_grounded_search=boom,
        wikipedia_search=boom,  # configured-free engine that crashes
        duckduckgo_search=lambda q, max_results: "",
        firecrawl_fetch=lambda u: None,
        _SENSEI_BRIDGE_URL="http://127.0.0.1:1",  # nothing listens
        _chrome_running=lambda: False,
    )
    by_name = {c.name: c for c in connections.check_all(fake)}
    assert by_name["Google (Serper)"].ok is True
    assert by_name["Brave"].ok is None  # no key = not set up, not broken
    assert by_name["Wikipedia"].ok is False  # crashed, reported, not raised
    assert by_name["DuckDuckGo"].ok is False
    assert by_name["Sensei bridge"].ok is False
    # Chrome closed is "not in use" (headless covers it), not broken.
    assert by_name["Chrome extension"].ok is None
    assert by_name["Headless browser"].ok is False
    summary = connections.render(list(by_name.values()))[-1]
    assert summary.startswith("1 working")


def test_report_reaches_the_conversation_in_plain_words(monkeypatch):
    """Live bug 2026-12-13: after `connections`, "what two are not set up?"
    got "which two do you mean?" — the report never entered history."""
    checks = [
        connections.Check("Search", "TinyFish", True, "searched"),
        connections.Check("Search", "Brave", None, "no key in ~/.master_ai_keys"),
        connections.Check("Search", "Google (Gemini)", None, "no key"),
        connections.Check("Browser", "Sensei bridge", False, "refused"),
    ]
    monkeypatch.setattr(connections, "check_all", lambda ma: checks)
    history = []
    master_ai._handle_connections(history)
    text = history[-1]["content"]
    assert (
        "NOT SET UP / NOT IN USE: Brave (no key in ~/.master_ai_keys); Google (Gemini) (no key)"
        in text
    )
    assert "BROKEN: Sensei bridge (refused)" in text
    assert "WORKING: TinyFish (searched)" in text


# ── Reading a page ──────────────────────────────────────────────────────
def test_fetch_page_failure_returns_none_not_error_text(monkeypatch):
    monkeypatch.setattr(tinyfish_client, "has_key", lambda: True)
    monkeypatch.setattr(
        tinyfish_client,
        "fetch_content",
        lambda urls, **k: {"results": [], "errors": ["blocked"]},
    )
    monkeypatch.setattr(master_ai, "firecrawl_fetch", lambda u: None)
    text, why = master_ai.fetch_page("https://example.com")
    assert text is None
    assert "TinyFish: blocked" in why


def test_fetch_page_uses_tinyfish_text(monkeypatch):
    monkeypatch.setattr(tinyfish_client, "has_key", lambda: True)
    monkeypatch.setattr(
        tinyfish_client,
        "fetch_content",
        lambda urls, **k: {"results": [{"title": "T", "text": "page body"}]},
    )
    text, source = master_ai.fetch_page("https://example.com")
    assert source == "TinyFish" and "page body" in text


def test_firecrawl_http_error_is_none(monkeypatch):
    monkeypatch.setattr(master_ai, "load_keys", lambda: {"firecrawl": "fc-x"})

    def gone(*a, **k):
        raise urllib.error.HTTPError("u", 410, "Gone", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", gone)
    assert master_ai.firecrawl_fetch("https://example.com") is None
    assert "410" in master_ai._LAST_FETCH_ERROR


# ── Keys ────────────────────────────────────────────────────────────────
def test_serper_and_brave_lines_are_read_from_the_keys_file():
    keys = keychain_kv.parse_kv_keys(
        "SERPER_API_KEY=a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0\n"
        "BRAVE_API_KEY=BSAx9y8z7w6v5u4t3s2r1q0p9o8n7m6\n"
    )
    assert keys.get("serper") and keys.get("brave")


# ── Browser ─────────────────────────────────────────────────────────────
def test_chrome_closed_routes_to_headless_and_never_queues(monkeypatch):
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: False)

    def must_not_queue(*a, **k):
        raise AssertionError("queued an extension action with Chrome closed")

    monkeypatch.setattr(urllib.request, "urlopen", must_not_queue)
    sent = []
    monkeypatch.setattr(
        headless_browser,
        "run",
        lambda k, t, v: sent.append((k, t)) or {"ok": True, "via": "headless"},
    )
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://a.b", "")
    assert sent == [("BROWSER_NAV", "https://a.b")]
    assert master_ai._action_ok(res)


def test_headless_failure_is_a_failed_action_with_a_hint(monkeypatch):
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: False)
    monkeypatch.setattr(headless_browser, "run", lambda k, t, v: {"error": "boom"})
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://a.b", "")
    assert not master_ai._action_ok(res)
    assert "SEARCH:" in res.data["hint"]


def test_headless_rejects_actions_it_cannot_do():
    assert (
        "isn't available"
        in headless_browser.run("BROWSER_CDP_MOUSE", "click 1 2")["error"]
    )


_PAGE = (
    "data:text/html,<title>T</title><h1>Hello there</h1>"
    "<input name=q><button onclick=\"document.querySelector('h1').innerText="
    "document.querySelector('input').value\">Go</button>"
)


@pytest.mark.skipif(
    not headless_browser.available()[0], reason="no Chrome/Playwright here"
)
def test_real_headless_browser_fills_clicks_and_reads_offline():
    """Drives the real headless Chrome on a local data: page (no network):
    type into a field, click a button that copies it into the heading, read
    it back — the same NAV → FILL → CLICK → READ chain the model emits."""
    assert headless_browser.run("BROWSER_NAV", _PAGE, timeout=60).get("title") == "T"
    assert "error" not in headless_browser.run(
        "BROWSER_FILL", "input[name=q]", "typed!"
    )
    assert "error" not in headless_browser.run("BROWSER_CLICK", "button")
    assert headless_browser.run("BROWSER_READ", "h1")["text"] == "typed!"
    miss = headless_browser.run("BROWSER_READ", "#nope")
    assert "no element matches" in miss["error"]


def _fake_proc(tmp_path, procs):
    for pid, (comm, args) in enumerate(procs, start=100):
        d = tmp_path / str(pid)
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in args) + b"\0")
    return str(tmp_path)


def test_sensei_own_headless_chrome_is_not_desktop_chrome(tmp_path):
    """Live bug 2026-12-13: our headless Chrome made Sensei think desktop
    Chrome was open, so the next BROWSER_* step went to the extension."""
    proc = _fake_proc(
        tmp_path,
        [
            (
                "chrome",
                ["/opt/google/chrome/chrome", "--headless=new", "--user-data-dir=x"],
            ),
            ("chrome", ["/opt/google/chrome/chrome", "--type=renderer"]),
            ("bash", ["bash"]),
        ],
    )
    assert master_ai._chrome_running(proc) is False


def test_desktop_chrome_counts(tmp_path):
    proc = _fake_proc(tmp_path, [("chrome", ["/opt/google/chrome/chrome"])])
    assert master_ai._chrome_running(proc) is True


def test_extension_that_cannot_reach_the_tab_falls_back_to_headless(monkeypatch):
    monkeypatch.setattr(master_ai, "_chrome_running", lambda: True)
    monkeypatch.delenv("MASTER_AI_BROWSER", raising=False)
    replies = iter(
        [
            b'{"action_id": "a1"}',
            b'{"ok": true, "result": {"ok": false, "error": "content script unavailable"}}',
        ]
    )

    class _R:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _R(next(replies)))
    monkeypatch.setattr(
        headless_browser, "run", lambda k, t, v: {"ok": True, "via": "headless"}
    )
    res = master_ai._dispatch_browser_action("BROWSER_NAV", "https://aol.com", "")
    assert master_ai._action_ok(res)
    assert res.data["via"] == "headless"


# ── 2026-12-13 live: Sensei auto-ran `pip install tahuti` (a stranger's
# PyPI package) with no approval; it shadowed Elijah's own `tahuti`. ──
def test_installing_packages_always_needs_approval():
    for cmd in (
        "pip list | grep tahuti; tahuti-mcp --help || pip install tahuti --quiet",
        "python3 -m pip install requests",
        "pip3 install --user tahuti",
        "uv pip install tahuti",
        "pipx install tahuti",
        "npm install -g some-cli",
        "cargo install ripgrep",
    ):
        assert master_ai._is_destructive(cmd), cmd


def test_harmless_commands_still_flow_in_auto():
    for cmd in (
        "pip list",
        "pip show tahuti",
        "npm test",
        "ls ~/projects",
        "pip --version",
    ):
        assert not master_ai._is_destructive(cmd), cmd


def test_sensei_is_told_tahuti_is_the_users_own_agent():
    """The system prompt (generated output Sensei actually receives) must
    say Tahuti is the user's project and never a PyPI install."""
    text = connections.prompt_inventory()
    assert "TAHUTI is the USER'S OWN agent" in text
    assert "never install it" in text
