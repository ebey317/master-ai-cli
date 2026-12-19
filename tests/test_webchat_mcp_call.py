"""The web chat lane runs read-only MCP_CALLs itself and refuses the rest."""

import sys
import types

import connections
import stt_server


def _fake_client(monkeypatch, calls):
    mod = types.ModuleType("sensei_mcp_client")

    def call_tool(server, tool, args):
        calls.append((server, tool, args))
        return {"ok": True, "result": {"hits": ["story one", "story two"]}}

    mod.call_tool = call_tool
    monkeypatch.setitem(sys.modules, "sensei_mcp_client", mod)


def test_read_only_search_runs_and_returns_the_results(monkeypatch):
    calls = []
    _fake_client(monkeypatch, calls)
    ok, text = stt_server._dispatch_mcp_call(
        'websearch web_search {"query": "AI news", "max_results": 3}'
    )
    assert ok
    assert calls == [
        ("websearch", "web_search", {"query": "AI news", "max_results": 3})
    ]
    assert "[MCP RESULT] websearch/web_search" in text
    assert "story one" in text


def test_tool_that_changes_things_is_not_run(monkeypatch):
    calls = []
    _fake_client(monkeypatch, calls)
    assert connections.needs_approval("email", "send_email")
    ok, text = stt_server._dispatch_mcp_call(
        'email send_email {"to": "a@b.c", "body": "hi"}'
    )
    assert not ok
    assert calls == []  # nothing was sent
    assert "needs the user's approval" in text


def test_bad_arguments_give_a_plain_error_and_run_nothing(monkeypatch):
    calls = []
    _fake_client(monkeypatch, calls)
    ok, text = stt_server._dispatch_mcp_call("websearch web_search {not json")
    assert not ok and calls == []
    assert "not valid JSON" in text
    ok, text = stt_server._dispatch_mcp_call("websearch")
    assert not ok and calls == []


def test_a_failing_tool_is_reported_not_raised(monkeypatch):
    mod = types.ModuleType("sensei_mcp_client")
    mod.call_tool = lambda s, t, a: {"ok": False, "error": "server down"}
    monkeypatch.setitem(sys.modules, "sensei_mcp_client", mod)
    ok, text = stt_server._dispatch_mcp_call('websearch web_search {"query": "x"}')
    assert not ok
    assert "server down" in text and "did not run" in text
