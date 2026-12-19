"""Headless write fence: the agent can only write inside its working folder.

Regression (2026-12-19): a headless benchmark run that did not know its
folder searched the home directory and renamed a function in a real project.
Oracle: the user-facing rule "headless runs may not change files outside the
working folder"; each test checks the real file system after a real
CREATE/EDIT/RUN action, so an implementation that only prints a warning, or
that sandboxes CREATE but not shell commands, fails.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

import headless_runner as hr

HERE = Path(__file__).resolve().parent


def _bwrap_works() -> bool:
    b = shutil.which("bwrap")
    if not b:
        return False
    return (
        subprocess.run(
            [b, "--ro-bind", "/", "/", "true"], capture_output=True
        ).returncode
        == 0
    )


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="bubblewrap unavailable")


@pytest.fixture()
def dirs(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    # Outside the work folder AND outside /tmp, so a private /tmp cannot
    # hide a write that reached the real disk.
    outside = Path(tempfile.mkdtemp(prefix="fence_outside_", dir=HERE))
    monkeypatch.chdir(work)
    monkeypatch.delenv("MASTER_AI_WRITE_FENCE", raising=False)
    monkeypatch.delenv("MASTER_AI_WRITE_ROOTS", raising=False)
    monkeypatch.setenv("MASTER_AI_CHECKPOINTS", "0")
    monkeypatch.setattr(hr, "_SANDBOX_OK", None)
    yield work, outside
    shutil.rmtree(outside, ignore_errors=True)


def act(kind, **kw):
    return hr._execute_action({"type": kind, **kw})


def test_create_inside_the_folder_works(dirs):
    work, _ = dirs
    act("create", target="notes/a.txt", content="hi")
    assert (work / "notes" / "a.txt").read_text() == "hi"


def test_create_and_edit_outside_are_refused(dirs):
    _, outside = dirs
    target = outside / "x.txt"
    out = act("create", target=str(target), content="nope")
    assert "Blocked write outside the working folder" in out
    assert not target.exists()

    target.write_text("original")
    out = act("edit", target=str(target), old="original", new="changed")
    assert "Blocked" in out
    assert target.read_text() == "original"


def test_parent_dir_and_symlink_escapes_are_refused(dirs):
    work, outside = dirs
    rel = Path("..") / ".." / outside.relative_to(outside.anchor)
    act("create", target=str(Path("/") / rel / "dots.txt"), content="x")
    (work / "link").symlink_to(outside)
    out = act("create", target="link/via_link.txt", content="x")
    assert "Blocked" in out
    assert list(outside.iterdir()) == []


@needs_bwrap
def test_shell_commands_cannot_write_outside(dirs):
    work, outside = dirs
    (outside / "keep.txt").write_text("original")
    out = act(
        "run",
        command=f"echo hacked > {outside}/keep.txt; echo new > {outside}/new.txt; "
        f"sed -i s/original/changed/ {outside}/keep.txt; echo ok > inside.txt",
    )
    assert "Read-only file system" in out  # the model is told why
    assert "[write fence]" in out and "disk is fine" in out
    assert (outside / "keep.txt").read_text() == "original"
    assert not (outside / "new.txt").exists()
    assert (work / "inside.txt").read_text().strip() == "ok"


@needs_bwrap
def test_allow_write_folders_are_writable(dirs, monkeypatch):
    _, outside = dirs
    monkeypatch.setenv("MASTER_AI_WRITE_ROOTS", str(outside))
    act("run", command=f"echo yes > {outside}/ok.txt")
    act("create", target=str(outside / "c.txt"), content="c")
    assert (outside / "ok.txt").read_text().strip() == "yes"
    assert (outside / "c.txt").read_text() == "c"


def test_without_a_sandbox_commands_are_refused_not_run_unfenced(dirs, monkeypatch):
    work, _ = dirs
    monkeypatch.setattr(hr.shutil, "which", lambda name: None)
    out = act("run", command="echo ran > marker.txt")
    assert "Blocked command" in out
    assert not (work / "marker.txt").exists()


def test_no_fence_flag_turns_it_off(dirs, monkeypatch):
    _, outside = dirs
    monkeypatch.setattr(hr.HeadlessRunner, "run", lambda self: "")
    hr.main(["--headless", "--task", "x", "--no-fence"])
    act("create", target=str(outside / "free.txt"), content="f")
    assert (outside / "free.txt").read_text() == "f"


def test_a_command_waiting_for_input_does_not_hang_the_run(dirs, monkeypatch):
    monkeypatch.setenv("MASTER_AI_CMD_TIMEOUT", "3")
    import time

    t0 = time.time()
    out = act("run", command="read answer; echo got:$answer")
    assert time.time() - t0 < 10
    assert "got:" in out  # stdin is closed, so read returns at once


def test_a_command_that_never_exits_is_stopped_and_reported(dirs, monkeypatch):
    monkeypatch.setenv("MASTER_AI_CMD_TIMEOUT", "2")
    import time

    t0 = time.time()
    # a backgrounded child keeps the output pipe open: the classic hang
    out = act("run", command="(sleep 300 &) ; echo started; sleep 300")
    assert time.time() - t0 < 15
    assert "started" in out
    assert "timed out after 2s" in out


@needs_bwrap
def test_scratch_files_in_tmp_vanish_and_the_folder_stays_clean(dirs):
    """The prompt tells the model to keep scratch work in /tmp (2026-12-19:
    task 6 left big.py.orig and fix.py behind). /tmp must really be
    writable and private to the run, or that instruction would fail."""
    work, _ = dirs
    note = hr._workdir_note()
    assert "Put backups, helper scripts and other scratch files in /tmp" in note
    out = act(
        "run",
        command="cp /etc/hostname /tmp/backup.orig && cat /tmp/backup.orig >/dev/null && echo ok",
    )
    assert "ok" in out
    assert not Path("/tmp/backup.orig").exists()  # private: gone after the run
    assert list(work.iterdir()) == []
