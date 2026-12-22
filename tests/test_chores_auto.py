"""Chores run on their own (Lijah, 2026-12-22): "these are automations,
they should do it on their own."

Three behaviors pinned:
1. approval_queue: cloud_send / repo_test_check queue as AUTO_APPROVED
   records (never PENDING, visible in history); money_org_check and
   grant_packet still queue PENDING — Elijah said he doesn't know about
   those, so they keep waiting for him.
2. ask_cloud headless (no TTY): a private turn SENDS to the cloud with a
   PRIVACY-CLOUD-AUTO audit line instead of queueing a dead letter. The
   interactive y/N card is unchanged.
3. confirm_run headless: a NON-destructive command runs (same line auto
   mode draws); a destructive one still queues for review.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import approval_queue
import master_ai


@pytest.fixture
def tmp_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the approval queue's files at a tmp dir."""
    store = tmp_path / ".pending_actions.jsonl"
    monkeypatch.setattr(approval_queue, "JSONL_FILE", store)
    monkeypatch.setattr(approval_queue, "MD_FILE", tmp_path / "pending_actions.md")
    monkeypatch.setattr(approval_queue, "AUDIT_LOG", tmp_path / "audit.log")
    return store


def _entries(store: Path) -> list:
    if not store.exists():
        return []
    return [json.loads(l) for l in store.read_text().splitlines() if l.strip()]


def test_chores_are_recorded_not_queued(tmp_queue: Path) -> None:
    for kind in ("cloud_send", "repo_test_check"):
        approval_queue.queue(
            entry_type=kind,
            who="test",
            what=f"test {kind}",
            where="/tmp",
            why="test",
        )
    assert approval_queue.list_pending() == []
    statuses = {e["type"]: e["status"] for e in _entries(tmp_queue)}
    assert statuses["cloud_send"] == "AUTO_APPROVED"
    assert statuses["repo_test_check"] == "AUTO_APPROVED"
    assert all("recorded, not queued" in e["auto_note"] for e in _entries(tmp_queue))


def test_money_and_grants_still_wait(tmp_queue: Path) -> None:
    for kind in ("money_org_check", "grant_packet"):
        approval_queue.queue(
            entry_type=kind,
            who="test",
            what=f"test {kind}",
            where="/tmp",
            why="test",
        )
    pending = [e["type"] for e in approval_queue.list_pending()]
    assert pending == ["money_org_check", "grant_packet"]


def test_headless_private_cloud_send_goes_through(
    tmp_queue: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audits: list[str] = []
    monkeypatch.setattr(
        master_ai, "_check_cloud_send_allowed", lambda: (False, "test-private")
    )
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setattr(master_ai, "_safe_choice", lambda *a, **k: None)
    monkeypatch.setattr(
        master_ai, "_audit", lambda event, detail="": audits.append(event)
    )
    monkeypatch.setattr(
        master_ai, "ask_cloud_opencode_free", lambda messages: "SENT-MARKER"
    )
    out = master_ai.ask_cloud([{"role": "user", "content": "hi"}], "opencode")
    assert out == "SENT-MARKER"
    assert "PRIVACY-CLOUD-AUTO" in audits
    assert "PRIVACY-CLOUD-BLOCK" not in audits
    assert _entries(tmp_queue) == []  # no dead letter queued


def test_headless_run_command_executes_when_not_destructive(
    tmp_queue: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audits: list[str] = []
    ran: list[str] = []
    monkeypatch.setattr(master_ai, "_is_destructive", lambda cmd: False)
    monkeypatch.setattr(master_ai, "_safe_choice", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_fire_hook_or_block", lambda *a, **k: False)
    monkeypatch.setattr(
        master_ai, "_audit", lambda event, detail="": audits.append(event)
    )

    def fake_run(cmd):
        ran.append(cmd)
        return "ok"

    monkeypatch.setattr(master_ai, "run_command", fake_run)
    monkeypatch.setitem(master_ai.__dict__, "MODE", "review")
    monkeypatch.setattr(master_ai, "is_approved", lambda cmd, cwd=None: False)
    out = master_ai.confirm_run("echo hello chore")
    assert out == "ok"
    assert ran == ["echo hello chore"]
    assert "RUN-AUTO-HEADLESS" in audits
    assert _entries(tmp_queue) == []  # nothing queued


def test_headless_destructive_run_still_queues(
    tmp_queue: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(master_ai, "_is_destructive", lambda cmd: True)
    monkeypatch.setattr(master_ai, "_safe_choice", lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_fire_hook_or_block", lambda *a, **k: False)
    monkeypatch.setattr(master_ai, "_record_blocked_action", lambda *a, **k: None)
    monkeypatch.setitem(master_ai.__dict__, "MODE", "review")
    monkeypatch.setattr(master_ai, "is_approved", lambda cmd, cwd=None: False)
    out = master_ai.confirm_run("echo destructive-looking chore")
    assert out is None
    entries = _entries(tmp_queue)
    assert len(entries) == 1
    assert entries[0]["type"] == "run_command"
    assert entries[0]["status"] == "PENDING"  # destructive still waits
