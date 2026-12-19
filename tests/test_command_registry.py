#!/usr/bin/env python3
"""Slash cleanup: removed commands must not be listed or completed, and
/clear history must describe what it actually does (wipe conversation
context, keep memory/facts)."""

import command_registry
import master_ai
import sensei_tui


def test_slash_cleanup_registry_and_help(capsys, monkeypatch):
    removed = ("gdrive", "restart", "commands")
    names = command_registry.names_sorted()
    for name in removed:
        assert name not in names

    hints = {row[0]: row[1] for row in command_registry.COMMANDS}
    assert hints["clear history"] == (
        "wipe conversation context (keeps memory + facts)"
    )

    for name in removed:
        assert name not in master_ai._COMPLETIONS

    assert sensei_tui._is_payload_command("gdrive") is False

    monkeypatch.setattr(master_ai, "read_nav_key", lambda _prompt: "next")
    master_ai.show_help()
    out = capsys.readouterr().out
    for token in ("/gdrive", "/restart", "/commands"):
        assert token not in out
    assert "clear history" in out
    assert "wipe conversation context (keeps memory + facts)" in out
