"""State of play: memory for the thinking layer.

2026-12-24: the composer had no memory of what it already suggested or whether
anything moved. These tests hold the read/write and the distance-line rules.
"""

from __future__ import annotations

import os
import tempfile

import pytest

import state_of_play as sop


@pytest.fixture(autouse=True)
def _tmp_state(monkeypatch):
    """Every test gets its own throwaway state file."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write("{}")
        path = f.name
    monkeypatch.setattr(sop, "_STATE_PATH", sop.Path(path))
    yield
    os.unlink(path)


def test_a_new_project_starts_active():
    p = sop.upsert("Gumroad store", lane="money", source="mail-content:money:7")
    assert p.name == "Gumroad store"
    assert p.status == "active"
    assert p.stuck_for_days == 0


def test_updating_a_project_keeps_older_fields():
    sop.upsert("Gumroad store", lane="money", why="products built but dark")
    sop.upsert("Gumroad store", distance="2 clicks from live")
    all_p = sop.load_all()
    assert all_p["Gumroad store"].why == "products built but dark"
    assert all_p["Gumroad store"].distance == "2 clicks from live"


def test_load_skips_done_and_dropped():
    sop.upsert("Active", lane="money")
    sop.upsert("Done", lane="school", status="done")
    sop.upsert("Dropped", lane="life", status="dropped")
    active = sop.load()
    assert list(active) == ["Active"]


def test_advance_resets_stuck_and_keeps_step():
    sop.upsert("FAFSA", lane="school", stuck_for_days=12, last_step="call the office")
    sop.advance("FAFSA", step_taken="called, waiting on reply")
    p = sop.load()["FAFSA"]
    assert p.stuck_for_days == 0
    assert p.status == "active"
    assert p.last_step == "called, waiting on reply"


def test_stall_increments_and_crosses_threshold():
    sop.upsert("Grant packet", lane="money", stuck_for_days=13)
    sop.stall("Grant packet")
    assert sop.load()["Grant packet"].status == "stalled"


def test_prune_removes_old_done_projects():
    sop.upsert("Old done", lane="money", status="done", updated="2026-11-01")
    sop.upsert("Recent done", lane="money", status="done", updated="2026-12-24")
    assert sop.prune(done_older_than_days=30) == 1
    assert "Old done" not in sop.load_all()
    assert "Recent done" in sop.load_all()


def test_distance_line_when_stuck():
    sop.upsert("Gumroad", lane="money", stuck_for_days=8, distance="2 clicks from live")
    assert "stuck for 8 days" in sop.distance_line("Gumroad")
    assert "2 clicks from live" in sop.distance_line("Gumroad")


def test_distance_line_is_empty_when_nothing_to_say():
    sop.upsert("Fresh", lane="built", stuck_for_days=2)
    assert sop.distance_line("Fresh") == ""


def test_context_for_composer_appends_when_source_matches():
    sop.upsert(
        "Gumroad",
        lane="money",
        source="mail-content:money:7",
        stuck_for_days=8,
        distance="2 clicks",
    )
    evidence = "3 products built and none on sale."
    out = sop.context_for_composer(evidence, "mail-content:money:7")
    assert "3 products built" in out
    assert "stuck for 8 days" in out
    assert "2 clicks" in out


def test_context_for_composer_passes_through_when_no_match():
    evidence = "grant closes in 9 days."
    assert sop.context_for_composer(evidence, "grant-deadlines") == evidence
