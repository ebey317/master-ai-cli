"""End-to-end test for longjob under a flaky model over 150 steps.

Simulates a model that:
- sometimes returns empty replies (None) -> triggers patient retry
- sometimes raises errors internally (caught, returned as None) -> triggers patient retry
- sometimes returns valid replies with directives
- fills history until shrink must trim
- repeats the same reply 5 times (triggering RepeatGuard)

Asserts:
- the job reaches step 150 valid replies,
- the system message and user-typed messages are never lost,
- a model repeating the same reply 5 times is stopped.

No sleeping: delays=(0,0,0) passed to ask_with_patience.
Tests check behavior, not source text.
"""

from __future__ import annotations

import threading

import longjob


def _make_flaky_callable():
    """Build a callable that cycles through flaky replies.

    Cycle of 9:
      0. None           (empty reply)
      1. None           (error caught internally, returned as None)
      2. VALID_REPLY    (valid)
      3-7. VALID_REPLY  (5 consecutive identical replies -> RepeatGuard)
      8. VALID_REPLY_2  (valid, different)

    Errors are caught inside the callable and returned as None, since
    ask_with_patience does not catch exceptions from call().
    """
    VALID_REPLY = "RUN: ls\nREAD: /tmp/test.txt\n"
    VALID_REPLY_2 = "RUN: echo done\nREAD: /tmp/done.txt\n"

    states = []
    for i in range(150):
        phase = i % 9
        if phase in (0, 1):
            states.append(None)  # empty or error -> None
        elif phase == 2:
            states.append(VALID_REPLY)
        elif 3 <= phase <= 7:
            states.append(VALID_REPLY)  # 5 repeats
        else:
            states.append(VALID_REPLY_2)

    index = 0

    def call():
        nonlocal index
        if index >= len(states):
            return VALID_REPLY_2  # steady state after cycle
        val = states[index]
        index += 1
        if val is None:
            return None
        return val

    return call


def test_flaky_model_reaches_150_steps():
    """Job reaches 150 valid replies despite empty replies and errors."""
    call = _make_flaky_callable()
    stop = threading.Event()

    steps = 0
    max_calls = 600  # safety cap: 4x the 150-step cycle
    calls = 0

    while steps < 150 and calls < max_calls:
        reply = longjob.ask_with_patience(call, stop, delays=(0, 0, 0))
        calls += 1
        if reply is None:
            continue
        steps += 1

    assert steps == 150, f"job stopped early at step {steps} after {calls} calls"
    assert not stop.is_set()


def test_system_and_user_messages_never_lost():
    """System message and user-typed messages survive shrink across 150 steps."""
    call = _make_flaky_callable()
    stop = threading.Event()

    system_msg = {"role": "system", "content": "You are Master AI."}
    user_msg = {"role": "user", "content": "run a long job"}
    history = [system_msg, user_msg]

    steps = 0
    max_calls = 600
    calls = 0

    while steps < 150 and calls < max_calls:
        reply = longjob.ask_with_patience(call, stop, delays=(0, 0, 0))
        calls += 1
        if reply is None:
            continue
        steps += 1
        history.append({"role": "assistant", "content": reply})
        history.append({"role": "user", "content": "[tool output]"})

        if longjob._size(history) > 5000:
            longjob.shrink(history, target_chars=2500)

    assert steps == 150, f"job stopped early at step {steps} after {calls} calls"

    # System message must still be present and unchanged.
    system_msgs = [m for m in history if m.get("role") == "system"]
    assert len(system_msgs) == 1
    assert system_msgs[0]["content"] == "You are Master AI."

    # User's typed message must still be present.
    user_msgs = [
        m
        for m in history
        if m.get("role") == "user" and m["content"] == "run a long job"
    ]
    assert len(user_msgs) >= 1


def test_repeat_guard_stops_after_5():
    """RepeatGuard stops when the same reply repeats 5 times."""
    call = _make_flaky_callable()
    stop = threading.Event()

    guard = longjob.RepeatGuard(limit=5)
    history = [
        {"role": "system", "content": "You are Master AI."},
        {"role": "user", "content": "run a long job"},
    ]

    stopped_early = False
    steps = 0
    max_calls = 600
    calls = 0

    while steps < 150 and calls < max_calls and not stopped_early:
        reply = longjob.ask_with_patience(call, stop, delays=(0, 0, 0))
        calls += 1
        if reply is None:
            continue
        steps += 1
        history.append({"role": "assistant", "content": reply})
        history.append({"role": "user", "content": "[tool output]"})

        if guard.stuck(reply, history):
            stopped_early = True
            break

        if longjob._size(history) > 4000:
            longjob.shrink(history, target_chars=2000)

    # The cycle has 5 consecutive identical replies (phases 3-7), so
    # RepeatGuard must trigger and stop the job.
    assert stopped_early, "RepeatGuard did not stop on 5 repeated replies"
