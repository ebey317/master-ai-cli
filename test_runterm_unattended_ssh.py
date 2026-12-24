"""RUNTERM of an unattended ssh check runs captured, so the model sees it.

2026-12-13 live: 16 `RUNTERM: ssh -o BatchMode=yes host 'test -f ...'`
checks in 16 seconds, each spawned in a new window; no output came back, so
the model asked again and again.
"""

import master_ai


def _wire(monkeypatch):
    calls = {"run": [], "spawn": []}
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setattr(
        master_ai, "confirm_run", lambda c: calls["run"].append(c) or "ran"
    )
    monkeypatch.setattr(master_ai, "_agent_repeat_blocked", lambda *a: False)
    monkeypatch.setattr(master_ai, "_desktop_launch_from_command", lambda c: None)
    monkeypatch.setattr(
        master_ai, "_launch_desktop_argv", lambda *a, **k: calls["spawn"].append(a)
    )
    return calls


def test_batch_ssh_check_runs_captured(monkeypatch):
    calls = _wire(monkeypatch)
    cmd = "ssh -o BatchMode=yes -o ConnectTimeout=5 elijah@100.116.62.2 'test -f ~/scripts/triage.py && echo yes'"
    assert master_ai.confirm_runterm(cmd) == "ran"
    assert calls["run"] == [cmd]


def test_interactive_ssh_is_not_captured(monkeypatch):
    calls = _wire(monkeypatch)
    for cmd in ("ssh elijah@100.116.62.2", "ssh -t -o BatchMode=yes host 'htop'"):
        assert not master_ai._is_unattended_ssh(cmd)
    assert calls["run"] == []


# 2026-12-13, Elijah: "remove the code that makes him open up other terminals."


def test_runterm_of_a_printing_command_runs_captured(monkeypatch):
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm("ls ~/scripts | wc -l") == "ran"
    assert calls["run"] == ["ls ~/scripts | wc -l"]


def test_runterm_of_an_interactive_command_is_refused_not_spawned(monkeypatch):
    calls = _wire(monkeypatch)
    blocked = []
    monkeypatch.setattr(
        master_ai, "_record_blocked_action", lambda *a: blocked.append(a)
    )
    monkeypatch.setattr(
        master_ai.subprocess, "Popen", lambda *a, **k: calls["spawn"].append(a)
    )
    assert master_ai.confirm_runterm("vim notes.txt") is None
    assert calls["run"] == [] and calls["spawn"] == []
    assert blocked and "EDIT" in blocked[0][2]  # the model gets a way forward
    # 2026-12-24: a live view with a printing form runs captured, no window.
    assert master_ai.confirm_runterm("htop") == "ran"
    assert calls["run"] == ["top -b -n 1 | head -n 40"] and calls["spawn"] == []
