#!/usr/bin/env python3
"""Regression tests for master_ai.py's live-code-reload detector.

_reload_if_code_changed() ends in os.execvp(), which would replace this
test process entirely if actually called -- every test here monkeypatches
it to a recorder instead, so it's fully exercised without ever exec'ing.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.expanduser("~/scripts"))

import master_ai  # noqa: E402


class AutoReloadTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp())
        self._orig_resume_flag = master_ai.RESUME_FLAG
        self._orig_carry_file = master_ai._RELOAD_CARRY_FILE
        self._orig_chats_dir = master_ai.CHATS_DIR
        self._orig_session_ts = master_ai.SESSION_TS
        self._orig_claimed = master_ai._SESSION_TS_CLAIMED
        self._orig_startup_mtime = master_ai._STARTUP_CODE_MTIME
        self._orig_execvp = os.execvp
        self._orig_save_session = master_ai.save_session
        self._orig_scrollback = master_ai._clear_tmux_scrollback

        master_ai.RESUME_FLAG = self._tmpdir / "resume_flag"
        master_ai._RELOAD_CARRY_FILE = self._tmpdir / "carry_file"
        master_ai.CHATS_DIR = self._tmpdir
        master_ai.SESSION_TS = "test-session"

        self.execvp_calls = []
        self.save_session_calls = []
        master_ai.os.execvp = lambda *a, **k: self.execvp_calls.append((a, k))
        # 2026-10-05: accept the full real signature — _reload_if_code_changed
        # now calls save_session(..., summarize_timeout=15.0) (since 80c8152),
        # and the old (h, silent=False)-only stub logged
        # AUTO_RELOAD_SAVE_ERROR and skipped the save, failing
        # test_resume_flag_points_at_the_saved_chat_log at baseline.
        master_ai.save_session = lambda h, silent=False, **k: (
            self.save_session_calls.append((h, silent))
        )
        master_ai._clear_tmux_scrollback = lambda *a, **k: None

    def tearDown(self):
        master_ai.RESUME_FLAG = self._orig_resume_flag
        master_ai._RELOAD_CARRY_FILE = self._orig_carry_file
        master_ai.CHATS_DIR = self._orig_chats_dir
        master_ai.SESSION_TS = self._orig_session_ts
        master_ai._SESSION_TS_CLAIMED = self._orig_claimed
        master_ai._STARTUP_CODE_MTIME = self._orig_startup_mtime
        os.execvp = self._orig_execvp
        master_ai.save_session = self._orig_save_session
        master_ai._clear_tmux_scrollback = self._orig_scrollback
        import shutil

        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_no_reload_when_file_unchanged(self):
        master_ai._STARTUP_CODE_MTIME = os.path.getmtime(
            os.path.abspath(master_ai.__file__)
        )
        master_ai._reload_if_code_changed([], "hello")
        self.assertEqual(self.execvp_calls, [])
        self.assertEqual(self.save_session_calls, [])

    def test_reload_triggers_when_file_changed(self):
        # Force a mismatch without touching the real file on disk.
        master_ai._STARTUP_CODE_MTIME = 1.0
        history = [{"role": "user", "content": "hi"}]
        master_ai._reload_if_code_changed(history, "what's next")

        self.assertEqual(len(self.execvp_calls), 1)
        args, _ = self.execvp_calls[0]
        self.assertEqual(args[0], sys.executable)
        self.assertIn("scripts/master_ai.py", args[1][1])

        self.assertEqual(len(self.save_session_calls), 1)
        saved_history, silent = self.save_session_calls[0]
        self.assertEqual(saved_history, history)
        self.assertTrue(silent)

    def test_pending_command_is_carried_across_the_reload(self):
        master_ai._STARTUP_CODE_MTIME = 1.0
        master_ai._reload_if_code_changed([], "finish the task list")
        self.assertEqual(
            master_ai._RELOAD_CARRY_FILE.read_text(), "finish the task list"
        )

    def test_resume_flag_points_at_the_saved_chat_log(self):
        master_ai._STARTUP_CODE_MTIME = 1.0
        master_ai._reload_if_code_changed([], "go")
        expected = str(master_ai.CHATS_DIR / f"{master_ai.SESSION_TS}.chat")
        self.assertEqual(master_ai._take_resume_flag(), (expected, True))

    def test_two_windows_on_one_profile_each_reopen_their_own_thread(self):
        """2026-12-24: a second Sensei on the same profile reloaded a second
        after Lijah's, overwrote the one shared resume note with a chat it had
        never saved, and his window came back with an empty thread. A reload
        keeps the process id (os.execvp), so each window must find its own."""
        from unittest import mock

        master_ai._STARTUP_CODE_MTIME = 1.0
        lijah_chat = self._tmpdir / "1000.chat"
        lijah_chat.write_text("YOU: keep this thread\n")

        with mock.patch("os.getpid", return_value=111):
            master_ai.SESSION_TS = "1000"
            master_ai._SESSION_TS_CLAIMED = "1000"  # its save claimed the name
            master_ai._reload_if_code_changed([{"role": "user", "content": "x"}], None)
        with mock.patch("os.getpid", return_value=222):
            master_ai.SESSION_TS = "1001"  # said nothing, so no 1001.chat
            master_ai._reload_if_code_changed([], None)

        self.assertEqual(len(self.execvp_calls), 2)
        # After the restart, Lijah's window (same pid) reopens his thread...
        with mock.patch("os.getpid", return_value=111):
            self.assertEqual(master_ai._take_resume_flag(), (str(lijah_chat), True))
            self.assertEqual(master_ai._take_resume_flag(), ("", False))  # used once
        # ...and the other window gets only its own (empty) one.
        with mock.patch("os.getpid", return_value=222):
            self.assertEqual(
                master_ai._take_resume_flag(),
                (str(self._tmpdir / "1001.chat"), True),
            )

    def test_carried_command_is_restored_as_pending_user_note(self):
        # Simulates the other half, on the fresh process's startup path.
        master_ai._RELOAD_CARRY_FILE.write_text("continue where we left off")
        if master_ai._RELOAD_CARRY_FILE.exists():
            carried = master_ai._RELOAD_CARRY_FILE.read_text()
            master_ai._RELOAD_CARRY_FILE.unlink(missing_ok=True)
            if carried:
                master_ai.PENDING_USER_NOTE = carried
        self.assertEqual(master_ai.PENDING_USER_NOTE, "continue where we left off")
        self.assertFalse(master_ai._RELOAD_CARRY_FILE.exists())
        master_ai.PENDING_USER_NOTE = ""


if __name__ == "__main__":
    unittest.main()
