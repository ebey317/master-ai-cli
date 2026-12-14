"""A test run that finds failing tests is a result, not a crashed tool.

2026-12-13 live: `pytest -q --maxfail=1` exited 1 on one flaky test; Sensei
skipped every remaining command and forced a "short closing answer" at step
2/300, so Elijah got a verdict built on 114 of 1,797 tests. pytest's own
exit codes (docs.pytest.org, "Exit codes"): 0 all passed, 1 some failed,
2 interrupted, 3 internal error, 4 usage error, 5 no tests collected.
"""

import pytest

import master_ai


def _fake_runs(monkeypatch, outcomes):
    ran = []

    def confirm_run(cmd):
        ran.append(cmd)
        exit_code, out = outcomes[cmd]
        return master_ai.RunResult(
            out, ok=exit_code == 0, exit_code=exit_code, command=cmd
        )

    monkeypatch.setattr(master_ai, "confirm_run", confirm_run)
    monkeypatch.setattr(master_ai, "_fire_on_blocked", lambda *a, **k: None)
    # Other test files leave Tahuti's pane mode or a pending block behind;
    # this is about the RUN chain, so pin both.
    monkeypatch.delenv("MASTER_AI_AGENT_DIR", raising=False)
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setattr(master_ai, "_LAST_BLOCKED_ACTION", {}, raising=False)
    return ran


def test_failing_tests_do_not_end_the_turn(monkeypatch):
    ran = _fake_runs(
        monkeypatch,
        {
            "pytest -q": (1, "1 failed, 114 passed"),
            "git status --short": (0, " M pupil.html"),
        },
    )
    history = []
    master_ai.process_reply(
        "RUN: pytest -q\nRUN: git status --short", history, continue_after_tools=True
    )
    text = "\n".join(m["content"] for m in history)
    assert ran == ["pytest -q", "git status --short"]  # chain kept going
    assert "1 failed, 114 passed" in text  # the model sees the test result
    assert "[TOOL FAILED]" not in text


def test_a_test_runner_that_could_not_run_still_stops(monkeypatch):
    # exit 4 = usage error: the tests never ran, that IS a failure
    ran = _fake_runs(
        monkeypatch,
        {
            "pytest --bogus-flag": (4, "error: unrecognized arguments"),
            "git status --short": (0, ""),
        },
    )
    history = []
    master_ai.process_reply(
        "RUN: pytest --bogus-flag\nRUN: git status --short",
        history,
        continue_after_tools=True,
    )
    assert ran == ["pytest --bogus-flag"]
    assert "[TOOL FAILED]" in "\n".join(m["content"] for m in history)


@pytest.mark.parametrize(
    "cmd, code, expected",
    [
        ("pytest -q --maxfail=1", 1, True),
        ("python3 -m pytest tests/", 1, True),
        ("python -m unittest discover", 1, True),
        ("PYTHONPATH=. pytest", 1, True),
        ("pytest -q", 2, False),  # interrupted
        ("pytest -q", 5, False),  # no tests collected
        ("cd proj && pytest", 1, False),  # the 1 could be cd failing
        ("pytest | tail -5", 1, False),  # exit is tail's, not pytest's
        ("python3 build.py", 1, False),  # not a test runner
        ("pytestify", 1, False),
    ],
)
def test_which_exits_count_as_test_results(cmd, code, expected):
    assert master_ai._is_test_failures_result(cmd, code) is expected
