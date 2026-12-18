"""A finished task list must not be re-injected into every turn."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import master_ai  # noqa: E402


def test_finished_task_list_injects_nothing(monkeypatch):
    monkeypatch.setattr(
        master_ai,
        "load_tasks",
        lambda: [{"text": "a", "done": True}, {"text": "b", "done": True}],
    )
    assert master_ai._build_task_list_context() == ""


def test_pending_tasks_are_still_injected(monkeypatch):
    monkeypatch.setattr(
        master_ai,
        "load_tasks",
        lambda: [
            {"text": "a", "done": True},
            {"text": "write the report", "done": False},
        ],
    )
    out = master_ai._build_task_list_context()
    assert "1/2 done" in out and "- write the report" in out
    assert "All tasks done" not in out


def test_no_tasks_injects_nothing(monkeypatch):
    monkeypatch.setattr(master_ai, "load_tasks", lambda: [])
    assert master_ai._build_task_list_context() == ""
