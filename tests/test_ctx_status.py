"""GET /status exposes the active model's context window and real token use.

Oracle: the numbers a (fake) already-loaded lane module reports are what the
snapshot returns, unchanged. A module that raises must not break /status, and
unknown values stay None (never 0, which would draw a misleading empty bar).
"""

import types

import stt_server


def _fake_module(window, tokens):
    m = types.SimpleNamespace()
    m._active_model_context_tokens = lambda: (window, "test")
    m._real_ctx_tokens_for_active_model = lambda: tokens
    return m


def _with_modules(monkeypatch, modules):
    monkeypatch.setattr(stt_server, "_API_MASTER_AI_MODULES", dict(modules))


def test_snapshot_reports_window_and_tokens(monkeypatch):
    _with_modules(monkeypatch, {"local": _fake_module(262144, 41000)})
    assert stt_server._ctx_snapshot() == {"ctx_window": 262144, "ctx_tokens": 41000}


def test_unknown_values_stay_none_not_zero(monkeypatch):
    _with_modules(monkeypatch, {"local": _fake_module(None, None)})
    assert stt_server._ctx_snapshot() == {"ctx_window": None, "ctx_tokens": None}


def test_no_loaded_module_is_all_none_and_loads_nothing(monkeypatch):
    _with_modules(monkeypatch, {})
    loaded = []
    monkeypatch.setattr(
        stt_server, "_load_api_master_ai_module", lambda lane: loaded.append(lane)
    )
    assert stt_server._ctx_snapshot() == {"ctx_window": None, "ctx_tokens": None}
    assert loaded == []  # a status poll must never import a lane module


def test_a_broken_module_does_not_break_status(monkeypatch):
    broken = types.SimpleNamespace(
        _active_model_context_tokens=lambda: (_ for _ in ()).throw(RuntimeError("x")),
        _real_ctx_tokens_for_active_model=lambda: 1,
    )
    _with_modules(monkeypatch, {"a": broken, "b": _fake_module(1000000, 5)})
    assert stt_server._ctx_snapshot() == {"ctx_window": 1000000, "ctx_tokens": 5}
