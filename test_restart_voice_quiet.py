"""A restart stays silent until Elijah speaks (2026-12-13: "the restart
voice, you can turn that off")."""

import master_ai


def test_speak_is_muted_after_a_restart(monkeypatch):
    played = []
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setattr(master_ai.subprocess, "Popen", lambda *a, **k: played.append(a))
    monkeypatch.setattr(master_ai.subprocess, "run", lambda *a, **k: played.append(a))
    monkeypatch.setattr(master_ai, "_QUIET_AFTER_RESTART", True)
    assert master_ai.speak("Picked back up. We were checking your machines.") is None
    assert played == []


def test_restart_voice_can_be_turned_back_on(monkeypatch):
    monkeypatch.setenv("MASTER_AI_RESTART_VOICE", "1")
    assert master_ai._restart_voice_on()
    monkeypatch.delenv("MASTER_AI_RESTART_VOICE")
    assert not master_ai._restart_voice_on()
