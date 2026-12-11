"""Behavioral tests for the AG-UI shim's auth gate and CORS policy.

The shim must fail CLOSED: with no extension token configured, the
state-changing endpoints reject requests (401) instead of authorizing them,
and no ``Access-Control-Allow-Origin: *`` is emitted. Flask is an optional,
undeclared dependency of this standalone shim, so the module is skipped when
Flask is not importable."""

import json
from unittest import mock

import pytest

agui_shim = pytest.importorskip("agui_shim")


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(
            {
                "reply": "hi",
                "actions": [],
                "session_id": "s1",
                "turn_id": "t1",
                "model": "m",
                "elapsed_s": 0.1,
            }
        ).encode("utf-8")


def test_no_token_cross_origin_post_is_rejected(monkeypatch):
    monkeypatch.setattr(agui_shim, "_EXT_TOKEN", None)
    client = agui_shim.APP.test_client()
    resp = client.post(
        "/agent/default/run",
        json={"messages": [{"role": "user", "content": "do something"}]},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 401
    assert resp.headers.get("Access-Control-Allow-Origin") != "*"


def test_extension_origin_without_token_is_rejected(monkeypatch):
    monkeypatch.setattr(agui_shim, "_EXT_TOKEN", None)
    client = agui_shim.APP.test_client()
    resp = client.post(
        "/extension/action_result",
        json={"action_id": "a1", "status": "done"},
        headers={"Origin": "chrome-extension://abc", "X-Master-AI-Token": "wrong"},
    )
    assert resp.status_code == 401
    assert resp.headers.get("Access-Control-Allow-Origin") is None


def test_valid_token_post_still_works(monkeypatch):
    monkeypatch.setattr(agui_shim, "_EXT_TOKEN", "tok-123")
    client = agui_shim.APP.test_client()
    with mock.patch.object(
        agui_shim.urllib.request, "urlopen", return_value=_FakeResponse()
    ):
        resp = client.post(
            "/agent/default/run",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={"X-Master-AI-Token": "tok-123"},
        )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True).lower()
    assert "runstarted" in body
    assert "hi" in body
