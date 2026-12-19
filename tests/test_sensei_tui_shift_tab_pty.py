"""Real-pty regression test for the Sensei TUI Shift+Tab mode cycle.

The TUI's Shift+Tab binding is easy to regress silently: a pty harness that
only unit-tests the handler closure would miss terminal-key encoding issues.
This test runs the real SenseiApp in a forked pty, sends the actual
Shift+Tab sequence (ESC [ Z), and checks the submitted mode commands after
each press.

Run with: SENSEI_PTY_TESTS=1 pytest tests/test_sensei_tui_shift_tab_pty.py
"""

import fcntl
import os
import pty
import select
import shutil
import struct
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

HARNESS = Path(__file__).with_name("tui_shift_tab_harness.py")


def _read_until(fd, timeout):
    """Drain the pty for up to timeout seconds; return output bytes."""
    end = time.time() + timeout
    chunks = []
    while time.time() < end:
        ready, _, _ = select.select([fd], [], [], 0.2)
        if not ready:
            continue
        try:
            data = os.read(fd, 65536)
        except OSError:
            break
        if not data:
            break
        chunks.append(data)
    return b"".join(chunks)


class TestShiftTabCycle(unittest.TestCase):
    def _run_cycle(self, initial, expected, prelude=None):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "submits.log"
            python = (
                os.environ.get("SENSEI_PYTHON")
                or shutil.which("python3")
                or sys.executable
            )

            pid, fd = pty.fork()
            if pid == 0:  # child
                os.environ["TERM"] = "xterm-256color"
                try:
                    fcntl.ioctl(
                        0,
                        termios.TIOCSWINSZ,
                        struct.pack("HHHH", 30, 100, 0, 0),
                    )
                except OSError:
                    pass
                os.execvpe(
                    python,
                    [python, str(HARNESS), "--log", str(log), "--mode", initial],
                    os.environ,
                )

            output = bytearray()
            try:
                # Let the TUI draw and take focus before sending keys.
                output += _read_until(fd, 6)
                if prelude:
                    os.write(fd, prelude.encode())
                    output += _read_until(fd, 1)
                for expected_mode in expected:
                    os.write(fd, b"\x1b[Z")  # real Shift+Tab
                    output += _read_until(fd, 2)
                    self.assertTrue(
                        log.exists(),
                        f"no submit recorded after Shift+Tab; pty tail: "
                        f"{bytes(output[-2000:])!r}",
                    )
                    submitted = log.read_text()
                    self.assertIn(
                        f"mode {expected_mode}",
                        submitted,
                        f"after Shift+Tab expected mode {expected_mode}; "
                        f"got {submitted!r}; pty tail: "
                        f"{bytes(output[-2000:])!r}",
                    )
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

    @unittest.skipUnless(
        os.environ.get("SENSEI_PTY_TESTS"),
        "set SENSEI_PTY_TESTS=1 to run the real-pty TUI test",
    )
    def test_cycle_from_plan(self):
        self._run_cycle("plan", ["review", "auto", "plan"])

    @unittest.skipUnless(
        os.environ.get("SENSEI_PTY_TESTS"),
        "set SENSEI_PTY_TESTS=1 to run the real-pty TUI test",
    )
    def test_cycle_from_auto(self):
        self._run_cycle("auto", ["plan", "review", "auto"])

    @unittest.skipUnless(
        os.environ.get("SENSEI_PTY_TESTS"),
        "set SENSEI_PTY_TESTS=1 to run the real-pty TUI test",
    )
    def test_cycle_with_text_in_input(self):
        # Regression: Shift+Tab used to start completion on any non-empty
        # input and never change mode. It must cycle like an empty prompt.
        self._run_cycle("auto", ["plan", "review", "auto"], prelude="hello")


if __name__ == "__main__":
    unittest.main()
