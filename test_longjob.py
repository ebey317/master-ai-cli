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


def test_a_hundred_step_job_fits_the_budget():
    assert longjob.MAX_STEPS >= 100
