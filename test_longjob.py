"""A long job survives full context, an empty model and 100+ steps."""

import threading

import longjob


def _job(steps):
    history = [
        {"role": "system", "content": "s" * 5000},
        {"role": "user", "content": "check all 100 files " + "please " * 200},
    ]
    for n in range(steps):
        history.append({"role": "assistant", "content": f"RUN: cat file{n}"})
        history.append(
            {"role": "user", "content": f"[RUN RESULT]\nfile{n}\n" + "x" * 3000}
        )
    return history


def test_trimming_frees_room_and_keeps_what_matters():
    history = _job(120)
    system, task, last = history[0]["content"], history[1]["content"], history[-1]
    latest = last["content"]
    freed = longjob.shrink(history, 60_000)
    assert freed > 200_000
    assert sum(len(m["content"]) for m in history[1:]) <= 60_000
    assert history[0]["content"] == system
    assert history[1]["content"] == task
    assert history[-1]["content"] == latest


def test_repeat_guard_stops_circles_but_not_progress():
    guard = longjob.RepeatGuard(limit=5)
    history = _job(1)
    for n in range(200):
        history.append({"role": "user", "content": f"[RUN RESULT]\n{n}"})
        assert not guard.stuck("RUN: echo tick", history)  # result keeps changing
    same = [guard.stuck("RUN: false", history) for _ in range(5)]
    assert same == [False, False, False, False, True]


def test_an_empty_model_is_retried_with_longer_waits():
    answers = iter([None, "", None, "done"])
    waits = []
    reply = longjob.ask_with_patience(
        lambda: next(answers),
        threading.Event(),
        notify=lambda _a, delay: waits.append(delay),
        delays=(0.001, 0.002, 0.003),
    )
    assert reply == "done" and waits == [0.001, 0.002, 0.003]


def test_stop_and_hopeless_failures_end_the_wait():
    stop = threading.Event()
    stop.set()
    calls = []
    assert longjob.ask_with_patience(lambda: calls.append(1), stop) is None
    assert len(calls) == 1
    calls.clear()
    longjob.ask_with_patience(
        lambda: calls.append(1), threading.Event(), give_up=lambda: True
    )
    assert len(calls) == 1


def test_step_cap_is_bounded_but_a_long_job_can_raise_it(monkeypatch):
    # 2026-12-28: default dropped 300 -> 40 after a live runaway; a real
    # 100-step job still fits by setting MASTER_AI_MAX_STEPS.
    import importlib

    monkeypatch.delenv("MASTER_AI_MAX_STEPS", raising=False)
    assert importlib.reload(longjob).MAX_STEPS == 40
    monkeypatch.setenv("MASTER_AI_MAX_STEPS", "120")
    assert importlib.reload(longjob).MAX_STEPS == 120
    monkeypatch.delenv("MASTER_AI_MAX_STEPS")
    importlib.reload(longjob)


def _step(history, failed):
    tag = "[TOOL FAILED]\nRUN command ran but failed" if failed else "[RUN RESULT]\nok"
    history.append({"role": "assistant", "content": "RUN: something different"})
    history.append({"role": "user", "content": tag})


def test_fail_guard_catches_the_live_mixed_pattern():
    # The 2026-12-28 runaway: fail, ok, ok, fail, fail. A "3 in a row"
    # streak never fires on this; 3 of the last 5 does, at step 5.
    guard, history = longjob.FailGuard(window=5, limit=3), _job(1)
    seen = []
    for failed in (True, False, False, True, True):
        _step(history, failed)
        seen.append(guard.step(history))
    assert seen == [False, False, False, False, True]


def test_fail_guard_lets_a_job_that_recovers_keep_going():
    guard, history = longjob.FailGuard(window=5, limit=3), _job(1)
    # at most 2 failures in any 5 consecutive steps, for 80 steps
    for failed in (True, False, False, False, True, False, False, False) * 10:
        _step(history, failed)
        assert not guard.step(history)


def test_fail_guard_never_recounts_old_messages_after_trimming():
    guard, history = longjob.FailGuard(window=5, limit=3), _job(1)
    _step(history, True)
    _step(history, True)
    assert not guard.step(history)  # one step, two failed commands
    longjob.shrink(history, 1_000)  # trimming must not re-trigger old failures
    for _ in range(3):
        _step(history, False)
        assert not guard.step(history)


def test_a_step_with_no_new_output_is_not_a_failure():
    guard, history = longjob.FailGuard(window=5, limit=3), _job(1)
    _step(history, True)
    guard.step(history)
    assert [guard.step(history) for _ in range(10)] == [False] * 10


def test_dead_model_chain_gets_three_attempts_not_six():
    # first call + retries at CONTINUATION_RETRY_DELAYS[0] (the outer wait)
    # and each delay in [1:] passed to ask_with_patience.
    calls = []
    longjob.ask_with_patience(
        lambda: calls.append(1),
        threading.Event(),
        delays=tuple(0.001 for _ in longjob.CONTINUATION_RETRY_DELAYS[1:]),
    )
    assert 1 + len(calls) == 3


def test_a_bare_tool_call_tag_is_not_an_answer():
    # 2026-12-29 live: the whole reply to "walk me through" was `<tool_call>`.
    for stub in (
        "<tool_call>",
        "  <tool_call>\n",
        "<tool_call></tool_call>",
        "<|tool_call|>",
        "<function_calls>",
    ):
        assert longjob.usable(stub) is None, stub
    assert longjob.usable("") is None and longjob.usable(None) is None
    real = 'Here are the drafts.\n<tool_call>{"name": "READ"}</tool_call>'
    assert longjob.usable(real) == real
    assert longjob.usable("READ: /tmp/x") == "READ: /tmp/x"


def test_patience_retries_past_a_dead_stub():
    import threading

    replies = iter(["<tool_call>", "the real answer"])
    got = longjob.ask_with_patience(
        lambda: next(replies), threading.Event(), delays=(0.0, 0.0)
    )
    assert got == "the real answer"
