"""Update snapshots and rollback against a local fake source (no network)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import update_rollback


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return p.stdout.strip()


def _init_repo(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-b", "master")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    return path


def _commit(path: Path, text: str, message: str) -> None:
    (path / "master_ai.py").write_text(text, encoding="utf-8")
    _git(path, "add", "master_ai.py")
    _git(path, "commit", "-m", message)


@pytest.fixture
def remote_and_work(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", str(remote)], check=True, capture_output=True
    )
    work = _init_repo(tmp_path / "work")
    _git(work, "remote", "add", "origin", str(remote))
    _commit(work, "v1\n", "v1")
    _git(work, "push", "-u", "origin", "master")

    # Advance the source without touching the working copy.
    upstream = tmp_path / "upstream"
    subprocess.run(
        ["git", "clone", str(remote), str(upstream)], check=True, capture_output=True
    )
    _commit(upstream, "v2\n", "v2")
    _git(upstream, "push", "origin", "master")

    monkeypatch.setenv("MASTER_AI_RELEASES", str(tmp_path / "releases"))
    return work, remote, tmp_path


def test_update_snapshots_and_rollback_restores_previous(remote_and_work):
    work, _remote, tmp = remote_and_work
    assert (work / "master_ai.py").read_text() == "v1\n"

    ok, msg = update_rollback.update_with_rollback(work)
    assert ok, msg
    assert (work / "master_ai.py").read_text() == "v2\n"

    ok, msg = update_rollback.rollback_release(work)
    assert ok, msg
    assert (work / "master_ai.py").read_text() == "v1\n"


def test_rollback_refuses_dirty_worktree(remote_and_work):
    work, _remote, _tmp = remote_and_work
    ok, _msg = update_rollback.update_with_rollback(work)
    assert ok
    (work / "local.txt").write_text("local\n", encoding="utf-8")
    ok, msg = update_rollback.rollback_release(work)
    assert not ok
    assert "Local changes" in msg


def test_no_network_leaves_tree_and_reports_plain_message(tmp_path, monkeypatch):
    repo = _init_repo(tmp_path / "offline")
    _git(repo, "remote", "add", "origin", "/definitely/not/a/repo")
    _commit(repo, "v1\n", "v1")
    monkeypatch.setenv("MASTER_AI_RELEASES", str(tmp_path / "releases"))

    ok, msg = update_rollback.update_with_rollback(repo)
    assert not ok
    assert "No network" in msg
    assert "Nothing was changed" in msg
    assert (repo / "master_ai.py").read_text() == "v1\n"
    # The snapshot still exists so the operator can inspect/roll back.
    assert update_rollback.latest_release(repo) is not None
