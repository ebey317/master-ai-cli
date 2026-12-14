"""Ctrl+C in Sensei: stop work, copy a selection, clear typed text, and quit
only on a second press within 2 seconds (it used to quit on the first)."""

import sensei_tui as t


def test_while_working_it_interrupts():
    assert t.ctrl_c_action(True, False, True, 0.0, 10.0) == "interrupt"


def test_selected_text_is_copied_and_typed_text_is_cleared():
    assert t.ctrl_c_action(False, True, True, 0.0, 10.0) == "copy"
    assert t.ctrl_c_action(False, False, True, 0.0, 10.0) == "clear"


def test_empty_box_needs_two_presses_within_two_seconds_to_quit():
    assert t.ctrl_c_action(False, False, False, 0.0, 10.0) == "arm"  # first press
    assert (
        t.ctrl_c_action(False, False, False, 10.0, 11.5) == "exit"
    )  # second, 1.5s later
    assert t.ctrl_c_action(False, False, False, 10.0, 13.0) == "arm"  # too late, re-arm


def test_copy_reports_failure_when_no_clipboard_tool(monkeypatch):
    monkeypatch.setattr(t.shutil, "which", lambda _c: None)
    assert t._copy_to_clipboard("x") is False


def test_sandbox_nobody_owner_gets_explained_to_the_model():
    import master_ai as m

    out = m._format_tool_result(
        "RUN", "ls -ld /media/x", "drwxr-xr-x 4 nobody nogroup 4096 x"
    )
    assert "the real owner is most likely root" in out
    plain = m._format_tool_result("RUN", "ls", "drwxr-xr-x 4 elijah elijah 4096 x")
    assert "Sensei note" not in plain
