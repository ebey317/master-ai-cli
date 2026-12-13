"""Fallback happens on FAILURE, never on speed (Elijah, 2026-12-13:
"fallback shouldn't be who answers first, it should be dead key, maxed out
key, session limit key").

Before: a pinned opencode-go::deepseek-v4-pro with a slow history (~12s mean)
had backups raced against it, and the faster backup's answer won every turn,
so the chosen model never answered. These drive the real ask_cloud path.
"""

import time

import master_ai

PIN = "opencode-go::deepseek-v4-pro"
MSGS = [{"role": "user", "content": "hi"}]


def _setup(monkeypatch, pin_reply, pin_delay=0.0):
    calls = []

    def fake_go(messages, model, label, timeout=120):
        calls.append(("pin", model))
        time.sleep(pin_delay)
        return pin_reply

    def fake_backup(messages, *a, **k):
        calls.append(("backup", None))
        return "backup answer"

    monkeypatch.setattr(master_ai, "_ask_opencode_go", fake_go)
    # The pin has a proven-slow history: exactly the case that used to race.
    monkeypatch.setattr(master_ai, "_lane_known_slow", lambda lane: True)
    monkeypatch.setattr(master_ai, "_cloud_allowed", lambda p: True)
    # Other tests leave private-content state behind; this test is about
    # lane choice, not the privacy gate, so the gate says "allowed".
    monkeypatch.setattr(master_ai, "_check_cloud_send_allowed", lambda: (True, ""))
    monkeypatch.setattr(master_ai, "_load_fallback_order", lambda: ["nvidia"])
    monkeypatch.setattr(master_ai, "_lane_rank", lambda lanes: lanes)
    monkeypatch.setattr(master_ai, "_lane_drop_dead", lambda lanes: lanes)
    monkeypatch.setattr(master_ai, "_ask_nvidia", fake_backup)
    monkeypatch.setattr(master_ai, "_pick_backup_lanes", lambda *a, **k: ["nvidia"])
    monkeypatch.delenv("MASTER_AI_ENABLE_HEDGE", raising=False)
    monkeypatch.setattr(master_ai, "PINNED_MODEL", PIN, raising=False)
    return calls


def test_slow_pinned_model_answers_itself_no_backup_called(monkeypatch):
    calls = _setup(monkeypatch, "deepseek answer", pin_delay=0.3)
    reply = master_ai.ask_cloud(MSGS, PIN)
    assert reply and "deepseek answer" in reply
    assert ("backup", None) not in calls  # nothing raced, nothing fell back


def test_failed_pinned_model_falls_back_and_backup_still_gets_time(monkeypatch):
    calls = _setup(monkeypatch, None)  # dead/maxed key: no reply
    # The pin burned the whole turn budget before failing.
    monkeypatch.setattr(master_ai, "_CLOUD_TURN_BUDGET_S", 1.0)
    orig = master_ai._call_with_hard_timeout

    def slow_fail(fn, messages, **kw):
        if kw.get("cloud_provider") == PIN:
            time.sleep(1.1)
            return None
        return orig(fn, messages, **kw)

    monkeypatch.setattr(master_ai, "_call_with_hard_timeout", slow_fail)
    reply = master_ai.ask_cloud(MSGS, PIN)
    assert reply and "backup answer" in reply
    assert ("backup", None) in calls


def test_race_only_when_explicitly_enabled(monkeypatch):
    monkeypatch.delenv("MASTER_AI_ENABLE_HEDGE", raising=False)
    assert master_ai._hedge_enabled() is False
    monkeypatch.setenv("MASTER_AI_ENABLE_HEDGE", "1")
    assert master_ai._hedge_enabled() is True
