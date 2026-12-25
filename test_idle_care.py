"""Idle chores happen only when idle, only when needed, and only once per idle spell."""

import idle_care
from idle_care import IdleCare, Settings, plan

S = Settings(compact_after_s=360, reload_after_s=180, compact_at=0.35)


def test_nothing_happens_while_you_are_active_or_the_chat_is_small():
    assert plan(30, 900_000, 1_000_000, True, S) == []
    assert plan(900, 100_000, 1_000_000, False, S) == []


def test_a_big_idle_conversation_is_compacted_before_any_reload():
    assert plan(400, 500_000, 1_000_000, True, S) == ["compact", "reload"]


def test_new_code_loads_after_a_shorter_quiet_spell():
    assert plan(200, 10, 1_000_000, True, S) == ["reload"]
    assert plan(100, 10, 1_000_000, True, S) == []


def test_an_unknown_window_never_triggers_compaction():
    assert plan(9999, 9_999_999, 0, False, S) == []


def test_the_timer_ticks_once_per_idle_spell_and_never_while_typing():
    now = [0.0]
    sent = []
    care = IdleCare(
        sent.append,
        lambda idle: ["compact"] if idle >= 360 else [],
        clock=lambda: now[0],
    )
    assert care.check() is False  # not at the prompt yet
    care.at_prompt(True)
    now[0] = 300
    assert care.check() is False  # not idle long enough
    now[0] = 400
    assert care.check() is True and sent == [idle_care.TICK]
    assert care.check() is False  # once per spell
    care.at_prompt(False)  # a command arrived
    care.at_prompt(True)  # and finished: a fresh spell
    now[0] = 400 + 400
    assert care.check() is True and len(sent) == 2


def test_a_command_arriving_during_the_check_cancels_the_tick():
    now = [1000.0]
    sent = []
    care = IdleCare(
        sent.append,
        lambda idle: care.at_prompt(False) or ["compact"],
        clock=lambda: now[0],
    )
    care.at_prompt(True)
    now[0] = 2000.0
    assert care.check() is False and sent == []


def test_the_idle_tidy_keeps_its_own_setting_when_live_compaction_moves(monkeypatch):
    # Lijah, 2026-12-24: live compaction at 85%, the tidy while away stays at
    # 35%. They used to share MASTER_AI_COMPACT_AT, so one moved the other.
    monkeypatch.delenv("MASTER_AI_IDLE_COMPACT_AT", raising=False)
    monkeypatch.setenv("MASTER_AI_COMPACT_AT", "0.85")
    settings = Settings.from_env()
    assert settings.compact_at == 0.35
    # A chat at 40% of the window, idle 15 minutes, is still tidied.
    assert plan(900, 400_000, 1_000_000, False, settings) == ["compact"]

    monkeypatch.setenv("MASTER_AI_IDLE_COMPACT_AT", "0.5")
    assert plan(900, 400_000, 1_000_000, False, Settings.from_env()) == []
