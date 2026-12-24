"""approval_queue in a test writes only throwaway files, never Lijah's real ones.

Until 2026-12-24 tests that redirected only the queue file still rewrote the
real `pending` page and appended to the real audit log (4,753 test lines).
The root conftest now points all three at throwaway files for every test.
"""

from pathlib import Path

import approval_queue as aq

REAL_FILES = [
    Path.home() / "scripts" / ".pending_actions.jsonl",
    Path.home() / "scripts" / "pending_actions.md",
    Path.home() / ".master_ai_audit.log",
    Path.home() / ".master_ai_audit_typed.jsonl",
]


def _stamp(path):
    if not path.exists():
        return None
    st = path.stat()
    return (st.st_size, st.st_mtime_ns)


def test_queue_and_reject_in_a_test_leave_the_real_files_alone():
    before = [_stamp(p) for p in REAL_FILES]
    eid = aq.queue(
        "run_command",
        who="test",
        what="echo hi",
        where="~",
        why="demo",
        payload={"cmd": "echo hi"},
    )
    assert aq.reject(eid) == (True, f"rejected {eid}")
    assert aq.get(eid)["status"] == "REJECTED"
    assert [_stamp(p) for p in REAL_FILES] == before


def test_the_page_is_still_written_where_the_test_points_it():
    aq.queue(
        "run_command",
        who="test",
        what="echo hi",
        where="~",
        why="demo",
        payload={"cmd": "echo hi"},
    )
    page = aq.MD_FILE.read_text()
    assert "echo hi" in page
    assert aq.MD_FILE not in REAL_FILES and aq.AUDIT_LOG not in REAL_FILES
