"""Headless runs must tell the model which folder it is working in.

Regression (parity bench, 2026-12-19): the prompt never named the working
directory, so the model assumed the home folder. Task 5 wrote parse_log.sh
to ~ instead of the task folder and task 3 searched the whole disk for a file
that sat in the folder it was started in. The contract checked here is the
generated prompt the runner delivers to the model, plus where the model's
file actually lands when it follows that prompt.
"""

import re

import headless_runner


def test_model_is_told_the_real_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = {}

    def model(history):
        seen.setdefault("system", history[0]["content"])
        return "All done."

    runner = headless_runner.HeadlessRunner(task="write report.txt", max_turns=3)
    runner._model_reply = model
    runner.run()

    assert seen["system"].startswith(headless_runner.HEADLESS_SYSTEM_PROMPT)
    assert f"Working directory: {tmp_path}" in seen["system"]


def test_a_model_that_follows_the_prompt_writes_into_the_task_folder(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    replies = []

    def model(history):
        if not replies:
            where = re.search(r"Working directory: (\S+)", history[0]["content"]).group(
                1
            )
            replies.append(1)
            return f"CREATE: {where}/report.txt\n<<<CONTENT\nok\nCONTENT"
        return "Wrote report.txt."

    runner = headless_runner.HeadlessRunner(task="write report.txt", max_turns=3)
    runner._model_reply = model
    runner.run()

    assert (tmp_path / "report.txt").read_text().strip() == "ok"
