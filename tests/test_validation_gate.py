"""Running the test suite must never write into Elijah's real ~/scripts/master.log.

Wrong behaviour caught: validation_gate keeps its own copy of LOG_FILE, so the
fail-closed tests wrote fake "VALIDATOR_CRASH: validator exploded" and
"VALIDATION_GATE_UNAVAILABLE ... None in sys.modules" lines into the real log
(over 1,300 of them), which made a healthy gate look like it crashed all day.
Oracle: the real file's size and mtime before and after, plus the isolated copy.
"""

from pathlib import Path
from unittest import mock

import validation_gate

REAL_LOG = Path.home() / "scripts" / "master.log"


def _snapshot():
    try:
        st = REAL_LOG.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def test_a_crashing_validator_is_logged_to_the_test_log_not_the_real_one():
    before = _snapshot()
    with mock.patch(
        "action_validation.validate_action",
        side_effect=RuntimeError("boom-isolation-check"),
    ):
        kept, blocked = validation_gate.gate({"run_cmds": ["ls"]})
    assert kept == {"run_cmds": []} and len(blocked) == 1  # still fails closed
    assert _snapshot() == before  # the real log was not touched
    assert "boom-isolation-check" in Path(validation_gate.LOG_FILE).read_text()


def test_a_missing_validation_module_is_logged_to_the_test_log_not_the_real_one():
    before = _snapshot()
    with mock.patch.dict("sys.modules", {"action_validation": None}):
        kept, blocked = validation_gate.gate({"run_cmds": ["ls"]})
    assert kept == {} and len(blocked) == 1  # still blocks everything
    assert _snapshot() == before
    assert "VALIDATION_GATE_UNAVAILABLE" in Path(validation_gate.LOG_FILE).read_text()
