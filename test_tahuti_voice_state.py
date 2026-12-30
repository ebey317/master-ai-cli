"""Voice states reach Tahuti's /events as typed SSE events."""

import threading

import stt_server


def _reset(monkeypatch, path):
    monkeypatch.setattr(stt_server, "_VOICE_STATE_FILE", path)
    monkeypatch.setattr(stt_server, "_VOICE_EVENTS", [])
    monkeypatch.setattr(stt_server, "_VOICE_EVENTS_LOCK", threading.Lock())
    monkeypatch.setattr(stt_server, "_last_voice_state", "")


def test_state_change_is_published_once(tmp_path, monkeypatch):
    path = tmp_path / "voice_state"
    _reset(monkeypatch, path)
    assert stt_server.set_voice_state("listening", path) == "listening"
    events = stt_server._drain_voice_events()
    assert len(events) == 1 and events[0]["name"] == "voice_state"
    assert events[0]["payload"]["state"] == "listening"
    assert "ts" in events[0]["payload"]
    assert stt_server._drain_voice_events() == []

    # A second process writing the file is picked up by the SSE poll.
    path.write_text("speaking")
    stt_server.poll_voice_state(path)
    assert stt_server._drain_voice_events()[0]["payload"]["state"] == "speaking"


def test_speech_events_are_published_in_order(tmp_path, monkeypatch):
    _reset(monkeypatch, tmp_path / "voice_state")
    stt_server.publish_voice_event("speech_start", {"turn_id": "t1"})
    stt_server.set_voice_state("speaking", tmp_path / "voice_state")
    stt_server.publish_voice_event("speech_end", {"turn_id": "t1"})
    events = stt_server._drain_voice_events()
    assert [e["name"] for e in events] == ["speech_start", "voice_state", "speech_end"]
    assert events[0]["payload"]["turn_id"] == "t1"
    try:
        stt_server.publish_voice_event("run_command", {})
    except ValueError:
        pass
    else:
        raise AssertionError("only voice events may be published")
    assert stt_server._drain_voice_events() == []


def test_invalid_state_is_refused(tmp_path, monkeypatch):
    _reset(monkeypatch, tmp_path / "voice_state")
    assert stt_server._normalize_voice_state("SPEAKING") == "speaking"
    assert stt_server._normalize_voice_state("exploding") == ""
    try:
        stt_server.set_voice_state("exploding", tmp_path / "voice_state")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid voice state must be refused")
    assert stt_server._drain_voice_events() == []
