"""Tests for /voice: menu, TTS on/off persistence, voice, and speed."""

from __future__ import annotations

import re

import master_ai


def _write_settings(path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_voice_status_reports_tts_voice_speed_and_stt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(master_ai, "_SETTINGS", tmp_path / "settings")
    monkeypatch.setattr(master_ai, "TTS_ENABLED", False)
    _write_settings(tmp_path / "settings", "TTS_OFF=1\n")

    master_ai._handle_voice("voice", "voice")
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)

    assert "Voice menu" in out
    assert "TTS: OFF" in out
    assert "aria" in out
    assert "Speed: 1.00x" in out
    assert "STT:" in out
    assert "stt_server :8080" in out


def test_voice_on_clears_tts_off_and_off_restores_it(tmp_path, monkeypatch, capsys):
    settings = tmp_path / "settings"
    monkeypatch.setattr(master_ai, "_SETTINGS", settings)
    monkeypatch.setattr(master_ai, "TTS_ENABLED", False)
    _write_settings(settings, "TTS_OFF=1\nSENSEI_MOUSE=1\n")

    master_ai._handle_voice("voice on", "voice on")
    out = capsys.readouterr().out
    assert "Voice on" in out
    assert master_ai.TTS_ENABLED is True
    assert "TTS_OFF" not in settings.read_text(encoding="utf-8")
    assert "SENSEI_MOUSE=1" in settings.read_text(encoding="utf-8")

    master_ai._handle_voice("voice off", "voice off")
    out = capsys.readouterr().out
    assert "Voice off" in out
    assert master_ai.TTS_ENABLED is False
    assert "TTS_OFF=1" in settings.read_text(encoding="utf-8")


def test_voice_speed_persists_and_rejects_out_of_range(tmp_path, monkeypatch, capsys):
    settings = tmp_path / "settings"
    monkeypatch.setattr(master_ai, "_SETTINGS", settings)
    _write_settings(settings, "")

    master_ai._handle_voice("voice speed 1.5", "voice speed 1.5")
    assert "1.50" in capsys.readouterr().out
    assert master_ai._voice_speed() == 1.5
    assert "VOICE_SPEED=1.50" in settings.read_text(encoding="utf-8")

    master_ai._handle_voice("voice speed 3", "voice speed 3")
    assert "between 0.5 and 2.0" in capsys.readouterr().out
    assert master_ai._voice_speed() == 1.5


def test_voice_voice_switches_and_rejects_unknown(tmp_path, monkeypatch, capsys):
    settings = tmp_path / "settings"
    monkeypatch.setattr(master_ai, "_SETTINGS", settings)
    _write_settings(settings, "")

    master_ai._handle_voice("voice voice joe", "voice voice joe")
    assert "Voice set to Joe" in capsys.readouterr().out
    assert master_ai._voice_name() == "joe"
    cfg = master_ai._voice_config()
    assert cfg is not None
    assert cfg["engine"] == "piper"
    assert "VOICE_VOICE=joe" in settings.read_text(encoding="utf-8")

    master_ai._handle_voice("voice voice batman", "voice voice batman")
    assert "Unknown voice: batman" in capsys.readouterr().out
    assert master_ai._voice_name() == "joe"


def test_voice_rate_scales_edge_tts():
    assert master_ai._voice_rate("+18%", 1.5) == "+27%"
    assert master_ai._voice_rate("+18%", 0.5) == "+9%"
    assert master_ai._voice_rate("+18%", 2.0) == "+36%"


def test_voice_is_registered():
    from command_registry import COMMANDS

    assert (
        "voice",
        "voice menu: status, on/off, voice, speed, stt",
        True,
        "settings",
    ) in COMMANDS
