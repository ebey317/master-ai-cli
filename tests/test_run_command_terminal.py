"""A RUN: command must never touch Sensei's own terminal.

Found 2026-12-22: Sensei ran its own test suite through run_command.
test_auto_reload.py fakes os.execvp but lets the real `stty sane` run, and
the command inherited Sensei's terminal as its stdin, so Sensei's terminal
dropped out of raw mode into line mode. From then on keys arrived only after
Enter and escape codes showed as text (`^[[200~`), until Sensei restarted.

Oracle: POSIX termios. A raw terminal (ICANON off) must still be raw after a
command runs `stty sane`, and `test -t 0` inside a command must be false.
"""

import os
import pty
import termios
import tty

import pytest

import approval_queue
import master_ai


@pytest.fixture
def run_env(monkeypatch, tmp_path):
    monkeypatch.setattr(master_ai, "AUDIT_LOG", tmp_path / "audit.log")
    monkeypatch.setattr(master_ai, "AUDIT_LOG_JSONL", tmp_path / "audit_typed.jsonl")
    monkeypatch.setattr(approval_queue, "JSONL_FILE", tmp_path / "pending.jsonl")
    monkeypatch.setattr(approval_queue, "MD_FILE", tmp_path / "pending.md")
    for name in (
        "_router_metric",
        "_print_run_success_summary",
        "_check_run_output_for_privacy",
        "_track_leading_cd",
    ):
        monkeypatch.setattr(master_ai, name, lambda *a, **k: None)
    monkeypatch.setattr(master_ai, "_build_sandbox_argv", lambda argv: argv)
    monkeypatch.setattr(master_ai, "_LAST_LIVE_TYPED_ACTIONS", [])


@pytest.fixture
def raw_terminal_as_stdin():
    """Put a fresh pty, in raw mode, on fd 0 the way Sensei's TUI holds its tty."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    saved = os.dup(0)
    os.dup2(slave, 0)
    try:
        yield slave
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(slave)
        os.close(master)


def test_stty_sane_in_a_run_leaves_senseis_terminal_raw(run_env, raw_terminal_as_stdin):
    master_ai.run_command("stty sane")
    lflag = termios.tcgetattr(raw_terminal_as_stdin)[3]
    assert not lflag & termios.ICANON, "a RUN put Sensei's terminal back in line mode"
    assert not lflag & termios.ECHO


def test_a_run_cannot_read_from_senseis_terminal(run_env, raw_terminal_as_stdin):
    out = master_ai.run_command("if test -t 0; then echo on-tty; else echo off-tty; fi")
    assert "off-tty" in out and "on-tty" not in out
