"""Regression: the verify-on-stop gate must give up after its cap.

2026-12-13 live bug: orchestration incremented the attempt counter from a
per-turn snapshot, so master_ai's counter was always written as 1 and the
gate fired on every step (Sensei re-asked the same question 36+ times,
showing "edited 0 file(s) ... attempt 0/2").
"""

import master_ai
import orchestration


def _simulate_gate_loop(max_steps: int = 50) -> list[tuple[int, int]]:
    """Drive the gate the way orchestration's continuation loop does:
    while the nudge is non-empty, count an attempt."""
    seen = []
    for _ in range(max_steps):
        if not master_ai._verify_on_stop_nudge():
            break
        attempt, paths = orchestration.bump_verify_attempt(master_ai)
        seen.append((attempt, len(paths)))
    return seen


def test_gate_stops_at_cap_and_reports_real_counts():
    master_ai._reset_turn_verify_state()
    master_ai._mark_turn_path_mutated("/tmp/example_module.py")
    seen = _simulate_gate_loop()
    cap = master_ai._VERIFY_STOP_MAX_ATTEMPTS
    # Fires exactly `cap` times, numbered 1..cap, each showing the 1 edited file.
    assert seen == [(n, 1) for n in range(1, cap + 1)]
    assert master_ai._verify_on_stop_nudge() is None


def test_gate_silent_when_nothing_edited():
    master_ai._reset_turn_verify_state()
    assert _simulate_gate_loop() == []
