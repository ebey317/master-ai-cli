"""Checkpoint/rewind behavior: create, edit, restore, and TUI menu navigation."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import checkpoints
import headless_runner
from sensei_tui import SenseiApp


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTER_AI_CHECKPOINTS", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("SENSEI_SESSION_ID", "test-session")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_edit_rewinds_old_bytes_and_leaves_other_files(env):
    target = env / "target.txt"
    other = env / "other.txt"
    target.write_text("old bytes\n", encoding="utf-8")
    other.write_text("keep me\n", encoding="utf-8")

    log: list[Path] = []
    result = headless_runner._execute_action(
        {
            "type": "edit",
            "target": str(target),
            "old": "old bytes",
            "new": "new bytes",
        },
        "test-session",
        log,
    )
    assert "Edited" in result
    assert target.read_text(encoding="utf-8") == "new bytes\n"
    assert len(log) == 1

    ok, msg = checkpoints.rewind("test-session", log[-1].name)
    assert ok, msg
    assert target.read_text(encoding="utf-8") == "old bytes\n"
    assert other.read_text(encoding="utf-8") == "keep me\n"


def test_create_rewinds_by_removing_the_file(env):
    created = env / "created.txt"
    log: list[Path] = []
    result = headless_runner._execute_action(
        {"type": "create", "target": str(created), "content": "new file"},
        "test-session",
        log,
    )
    assert "Created" in result
    assert created.exists()

    ok, msg = checkpoints.rewind("test-session", log[-1].name)
    assert ok, msg
    assert not created.exists()


def test_rewind_never_touches_files_outside_the_touched_set(env):
    touched = env / "touched.txt"
    untouched = env / "untouched.txt"
    touched.write_text("before\n", encoding="utf-8")
    untouched.write_text("outside\n", encoding="utf-8")

    log: list[Path] = []
    headless_runner._execute_action(
        {
            "type": "edit",
            "target": str(touched),
            "old": "before",
            "new": "after",
        },
        "test-session",
        log,
    )
    assert touched.read_text(encoding="utf-8") == "after\n"

    ok, msg = checkpoints.rewind("test-session", log[-1].name)
    assert ok, msg
    assert touched.read_text(encoding="utf-8") == "before\n"
    assert untouched.read_text(encoding="utf-8") == "outside\n"


def test_list_returns_newest_ten(env):
    for i in range(12):
        p = env / f"f{i}.txt"
        p.write_text(f"v{i}\n", encoding="utf-8")
        headless_runner._execute_action(
            {"type": "create", "target": str(p), "content": f"v{i}"},
            "test-session",
            [],
        )
    cps = checkpoints.list_checkpoints("test-session", 10)
    assert len(cps) == 10
    assert cps[0]["id"] == 12
    assert cps[-1]["id"] == 3


def test_parallel_reads_preserve_order_and_are_faster(monkeypatch, env):
    files = [env / f"read{i}.txt" for i in range(5)]
    for i, p in enumerate(files):
        p.write_text(f"data{i}\n", encoding="utf-8")

    def slow_read(path: str) -> str:
        time.sleep(0.2)
        return f"read {Path(path).name}"

    monkeypatch.setattr(headless_runner, "_read_file", slow_read)
    actions = [{"type": "read", "target": str(p)} for p in files]
    started = time.perf_counter()
    results = headless_runner._execute_actions(actions, "test-session", [])
    elapsed = time.perf_counter() - started

    assert results == [f"read {p.name}" for p in files]
    # Five 0.2s reads should not take ~1.0s when run in parallel.
    assert elapsed < 0.65


def test_parallel_reads_stops_at_a_write(monkeypatch, env):
    target = env / "target.txt"
    target.write_text("old\n", encoding="utf-8")
    created = env / "created.txt"

    def slow_read(path: str) -> str:
        time.sleep(0.2)
        return f"read {Path(path).name}"

    monkeypatch.setattr(headless_runner, "_read_file", slow_read)
    actions = [
        {"type": "read", "target": str(target)},
        {"type": "create", "target": str(created), "content": "new"},
        {"type": "read", "target": str(target)},
    ]
    started = time.perf_counter()
    results = headless_runner._execute_actions(actions, "test-session", [])
    elapsed = time.perf_counter() - started

    assert results[0] == "read target.txt"
    assert "Created" in results[1]
    assert results[2] == "read target.txt"
    # Read -> write -> read cannot collapse into one parallel batch.
    assert elapsed >= 0.35


def test_parallel_reads_can_be_disabled(monkeypatch, env):
    monkeypatch.setenv("MASTER_AI_PARALLEL_READS", "0")
    target = env / "target.txt"
    target.write_text("old\n", encoding="utf-8")

    def slow_read(path: str) -> str:
        time.sleep(0.2)
        return f"read {Path(path).name}"

    monkeypatch.setattr(headless_runner, "_read_file", slow_read)
    actions = [{"type": "read", "target": str(target)} for _ in range(3)]
    started = time.perf_counter()
    results = headless_runner._execute_actions(actions, "test-session", [])
    elapsed = time.perf_counter() - started

    assert results == ["read target.txt"] * 3
    assert elapsed >= 0.55


class _FakeLayout:
    def focus(self, _widget):
        return None


class _FakeApp:
    layout = _FakeLayout()


class _FakeContainer:
    def __init__(self):
        self.content = None


class _FakeUI:
    def __init__(self):
        self._menu = None
        self._menu_visible = False
        self._picker_container = _FakeContainer()
        self._app = _FakeApp()
        self._input = object()
        self.output: list[str] = []

    def write(self, text: str) -> None:
        self.output.append(text)

    def _draw_menu(self) -> None:
        return None


def test_rewind_menu_lists_newest_and_confirms_before_restore(env):
    target = env / "menu.txt"
    target.write_text("original\n", encoding="utf-8")
    log: list[Path] = []
    headless_runner._execute_action(
        {
            "type": "edit",
            "target": str(target),
            "old": "original",
            "new": "changed",
        },
        "test-session",
        log,
    )
    assert target.read_text(encoding="utf-8") == "changed\n"

    ui = _FakeUI()
    menu = SenseiApp._rewind_menu(ui)  # type: ignore[arg-type]
    assert "menu.txt" in menu.render_lines()[0][1]
    assert menu.options[0][1] == str(log[-1].name)

    # Enter selects the newest checkpoint and opens the card.
    menu.handle_key("enter")
    assert ui._menu is not None
    assert "Restore checkpoint?" in ui._menu.title
    assert ui._menu.options[0][0] == "Yes, restore"

    # Cancel is the safe default path.
    ui._menu.handle_key("down")  # Cancel
    ui._menu.handle_key("enter")
    assert target.read_text(encoding="utf-8") == "changed\n"

    # Yes restores the old bytes and writes a visible card.
    ui._menu = SenseiApp._rewind_menu(ui)  # type: ignore[arg-type]
    ui._menu.handle_key("enter")
    ui._menu.handle_key("enter")
    assert target.read_text(encoding="utf-8") == "original\n"
    assert any("restored checkpoint" in line for line in ui.output)
