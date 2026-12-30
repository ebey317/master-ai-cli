"""Picking a cloud model approves cloud sends; picking a local model keeps
private turns local without a prompt; auto routing still asks.
Operator decision 2026-12-16."""

import pytest

import master_ai
import routing


@pytest.fixture
def private_turn(monkeypatch):
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE", True)
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE_REASONS", ["secret path"])
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE_APPROVED", False)
    monkeypatch.setattr(master_ai, "_PRIVACY_APPROVED_FOR_SESSION", False)
    yield
    routing.PINNED_MODEL = None


def test_cloud_model_pinned_sends_without_asking(private_turn, monkeypatch):
    monkeypatch.setattr(routing, "PINNED_MODEL", "meta::muse-spark-1.3")
    ok, why = master_ai._check_cloud_send_allowed()
    assert ok and "cloud model selected" in why


def test_local_model_pinned_stays_local_without_asking(private_turn, monkeypatch):
    monkeypatch.setattr(routing, "PINNED_MODEL", "qwen2.5:7b")
    ok, why = master_ai._check_cloud_send_allowed()
    assert not ok and "local" in why


def test_auto_routing_still_needs_approval(private_turn, monkeypatch):
    monkeypatch.setattr(routing, "PINNED_MODEL", None)
    ok, _ = master_ai._check_cloud_send_allowed()
    assert not ok


def test_cloud_pin_never_shows_the_prompt(private_turn, monkeypatch):
    """Through the real ask_cloud: no y/N card is asked for on a cloud pin."""
    monkeypatch.setattr(routing, "PINNED_MODEL", "meta::muse-spark-1.3")
    asked = []
    monkeypatch.setattr(
        master_ai, "_safe_choice", lambda *a, **k: asked.append(a) or "n"
    )
    monkeypatch.setattr(
        master_ai, "ask_cloud_opencode_free", lambda m: "ok", raising=False
    )
    try:
        master_ai.ask_cloud([{"role": "user", "content": "hi"}], provider="opencode")
    except Exception:
        pass  # provider plumbing past the gate is out of scope
    assert asked == []


def test_non_private_turn_unchanged(monkeypatch):
    monkeypatch.setattr(master_ai, "_TURN_PRIVATE", False)
    monkeypatch.setattr(routing, "PINNED_MODEL", "qwen2.5:7b")
    assert master_ai._check_cloud_send_allowed() == (True, "")
