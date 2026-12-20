"""Slash list: a command with several options shows once and opens an
arrow-key menu of its options, each with what it does (2026-12-19, Lijah).

The unit tests drive the real menu and the real slash-list filter. The pty
test runs the real SenseiApp in a terminal, types /mode, moves with the
arrow keys and checks the command it actually sends.
Run the pty part with: SENSEI_PTY_TESTS=1 pytest tests/test_sensei_tui.py
"""

import fcntl
import os
import pty
import shutil
import struct
import sys
import tempfile
import termios
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_sensei_tui_shift_tab_pty import _read_until  # noqa: E402

import sensei_tui  # noqa: E402
import settings_menu  # noqa: E402

HARNESS = Path(__file__).with_name("tui_shift_tab_harness.py")


def _menu(options):
    picked = []
    return settings_menu.OptionsMenu(" t ", options, picked.append), picked


def test_options_menu_moves_wraps_and_picks():
    m, picked = _menu([("mode", "show"), ("mode plan", "plans"), ("mode auto", "runs")])
    m.handle_key("down")
    m.handle_key("down")
    m.handle_key("down")  # wraps back to the top
    m.handle_key("up")  # and up wraps to the bottom
    m.handle_key("enter")
    assert picked == ["mode auto"] and m.closed


def test_right_picks_and_left_or_escape_close_without_picking():
    m, picked = _menu([("a", ""), ("b", "")])
    m.handle_key("down")
    m.handle_key("right")
    assert picked == ["b"]
    for key in ("left", "escape"):
        m, picked = _menu([("a", ""), ("b", "")])
        m.handle_key(key)
        assert picked == [] and m.closed


def test_each_option_shows_what_it_does():
    m, _ = _menu(
        [("mode plan", "brainstorms + drafts plans"), ("mode auto", "runs commands")]
    )
    lines = [text for _, text in m.render_lines()]
    assert (
        lines[0].startswith("> /mode plan") and "brainstorms + drafts plans" in lines[0]
    )
    assert "runs commands" in lines[1]
    assert "Up/Down" in lines[-1]


def test_slash_list_shows_repeated_commands_once():
    shown = sensei_tui._menu_command_matches("/")
    registry = sensei_tui.COMMAND_MENU_GROUPS["/"]
    assert len(shown) < len(registry)
    assert shown.count("mode") == 1 and "mode plan" not in shown
    assert "reason" in shown and not any(c.startswith("reason ") for c in shown)
    assert "reasoning status" not in shown
    # the options behind the single row are all still reachable
    assert set(sensei_tui.COMMAND_OPTION_GROUPS["mode"]) >= {
        "mode plan",
        "mode review",
        "mode auto",
    }
    assert "reason max:" in sensei_tui.COMMAND_OPTION_GROUPS["reason"]


def test_typing_the_command_and_a_space_lists_its_options():
    shown = sensei_tui._menu_command_matches("/mode ")
    assert {"mode plan", "mode review", "mode auto"} <= set(shown)


class TestOptionsMenuInRealTerminal(unittest.TestCase):
    def _run(self, keys):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "submits.log"
            python = (
                os.environ.get("SENSEI_PYTHON")
                or shutil.which("python3")
                or sys.executable
            )
            pid, fd = pty.fork()
            if pid == 0:
                os.environ["TERM"] = "xterm-256color"
                try:
                    fcntl.ioctl(
                        0, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 110, 0, 0)
                    )
                except OSError:
                    pass
                os.execvpe(
                    python,
                    [python, str(HARNESS), "--log", str(log), "--mode", "plan"],
                    os.environ,
                )
            out = bytearray()
            try:
                out += _read_until(fd, 6)
                for chunk, wait in keys:
                    os.write(fd, chunk)
                    out += _read_until(fd, wait)
                return (log.read_text() if log.exists() else ""), bytes(out)
            finally:
                try:
                    os.kill(pid, 15)
                except ProcessLookupError:
                    pass
                try:
                    os.waitpid(pid, 0)
                except ChildProcessError:
                    pass
                try:
                    os.close(fd)
                except OSError:
                    pass

    @unittest.skipUnless(os.environ.get("SENSEI_PTY_TESTS"), "set SENSEI_PTY_TESTS=1")
    def test_slash_mode_opens_menu_and_arrow_pick_runs_it(self):
        submitted, screen = self._run(
            [(b"/mode", 1), (b"\r", 2), (b"\x1b[B", 1), (b"\r", 2)]
        )
        self.assertIn(b"Esc back", screen)  # the options menu was drawn
        self.assertEqual(submitted.strip().splitlines(), ["mode auto"], screen[-1500:])

    @unittest.skipUnless(os.environ.get("SENSEI_PTY_TESTS"), "set SENSEI_PTY_TESTS=1")
    def test_escape_closes_the_menu_and_sends_nothing(self):
        submitted, screen = self._run([(b"/mode", 1), (b"\r", 2), (b"\x1b", 2)])
        self.assertEqual(submitted.strip(), "", screen[-1500:])


# --- type-to-filter and Tab in the options menu (Hermes parity, Lijah 2026-12-20) ---
# Oracle: Hermes' own ranking (command prefix/word/substring, then description) and its
# Tab rule (accept the highlighted choice, then open the next level).


def test_tab_keeps_the_slash_and_opens_the_next_level_for_a_command_with_options():
    assert sensei_tui.tab_accept_text("mode") == ("/mode ", True)
    assert sensei_tui.tab_accept_text("reason") == ("/reason ", True)


def test_tab_on_a_payload_command_waits_for_text_and_on_a_plain_one_just_completes():
    assert sensei_tui.tab_accept_text("remember:") == ("/remember:", False)
    assert sensei_tui.tab_accept_text("read") == ("/read ", False)
    assert sensei_tui.tab_accept_text("doctor") == ("/doctor", False)
