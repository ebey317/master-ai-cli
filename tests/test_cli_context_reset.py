"""Behavioral tests for /restart and /clear history: context reset, not engine restart."""

from __future__ import annotations

import master_ai
from command_registry import COMMANDS


def test_context_reset_alias_matches_behavior():
    for cmd in (
        "restart",
        "restart session",
        "clear history",
        "new topic",
        "reset context",
    ):
        assert master_ai._is_context_reset_command(cmd) is True
    for cmd in ("new", "clear", "kick"):
        assert master_ai._is_context_reset_command(cmd) is False


def test_registry_descriptions_do_not_promise_engine_restart():
    descriptions = {cmd[0]: cmd[1] for cmd in COMMANDS}

    assert "not engine restart" in descriptions["restart"]
    assert "conversation context" in descriptions["clear history"]
    assert "clear input history" not in descriptions["clear history"]
    assert descriptions["new"] == "full session reset + engine restart"
    assert descriptions["clear"] == "full session reset + engine restart (same as new)"
