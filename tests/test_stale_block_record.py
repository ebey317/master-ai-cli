"""A leftover block record must not turn a later, unrelated failure into 'blocked'."""

from contextlib import ExitStack
from unittest import mock

import master_ai
from tests.test_master_ai_core import _patch_common


def _run_reply(reply, stale_block):
    failed = master_ai.RunResult(
        "tail: cannot open '/home/u/MD/webui_batches.log': No such file or directory",
        ok=False,
        exit_code=1,
        command="tail -30 /home/u/MD/webui_batches.log",
    )
    with ExitStack() as st:
        _patch_common(st, MODE="auto")
        st.enter_context(
            mock.patch.object(master_ai, "confirm_run", lambda c, **k: failed)
        )
        master_ai._LAST_BLOCKED_ACTION = stale_block
        h = []
        master_ai.process_reply(reply, h)
    return "\n".join(m["content"] for m in h if m["role"] == "user")


def test_failed_command_is_not_reported_as_blocked_by_a_stale_record():
    feedback = _run_reply(
        "Reading the log.\nRUN: tail -30 /home/u/MD/webui_batches.log",
        {
            "command": "rm -rf ~/old",
            "reason": "destructive delete",
            "audit_kind": "RUN-BLOCK",
        },
    )
    assert "[TOOL BLOCKED]" not in feedback
    assert "No such file or directory" in feedback
    assert master_ai._LAST_BLOCKED_ACTION == {}


def test_record_for_this_command_is_still_reported_as_blocked():
    feedback = _run_reply(
        "RUN: tail -30 /home/u/MD/webui_batches.log",
        {
            "command": "tail -30 /home/u/MD/webui_batches.log",
            "reason": "fence",
            "audit_kind": "RUN-BLOCK",
        },
    )
    assert "[TOOL BLOCKED]" in feedback
