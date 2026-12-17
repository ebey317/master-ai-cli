"""Tahuti first slice: typed open_surface events on Sensei's /events."""

import threading

import pytest

import stt_server


@pytest.fixture(autouse=True)
def _clean_queue(monkeypatch):
    monkeypatch.setattr(stt_server, "_SURFACE_EVENTS", [])
    monkeypatch.setattr(stt_server, "_SURFACE_EVENTS_LOCK", threading.Lock())
    yield


def test_open_surface_event_is_typed_and_consumed_once():
    event = stt_server.emit_open_surface(
        "common-ai", turn_id="turn-7", action_id="action-3", reason="voice intent"
    )
    assert event["surface"] == "common-ai"
    assert event["url"].endswith("/?panel=common-ai")
    assert event["turn_id"] == "turn-7"
    assert event["action_id"] == "action-3"
    assert stt_server._drain_open_surfaces() == [event]
    assert stt_server._drain_open_surfaces() == []  # one card receives it


def test_surface_and_url_are_allow_listed():
    with pytest.raises(ValueError):
        stt_server.emit_open_surface("arbitrary-surface")
    with pytest.raises(ValueError):
        stt_server.emit_open_surface("common-ai", url="javascript:alert(1)")
    with pytest.raises(ValueError):
        stt_server.emit_open_surface("common-ai", url="https://evil.example/")


def test_voice_intent_only_maps_the_explicit_phrase():
    assert (
        stt_server._surface_intent_from_text("Tahuti, show me Common AI please")
        == "common-ai"
    )
    assert (
        stt_server._surface_intent_from_text("show me the common AI panel")
        == "common-ai"
    )
    assert stt_server._surface_intent_from_text("show me the weather") is None
    assert stt_server._surface_intent_from_text("open common file") is None
