"""Tests for the headless task/delegation mode."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import headless_runner


def test_headless_runner_loads_task_from_string():
    runner = headless_runner.HeadlessRunner(task="Say hello")
    assert runner._load_task() == "Say hello"


def test_headless_runner_loads_task_from_file(tmp_path):
    task_file = tmp_path / "task.md"
    task_file.write_text("List files")
    runner = headless_runner.HeadlessRunner(task_file=str(task_file))
    assert runner._load_task() == "List files"


def test_headless_runner_continues_after_one_no_action_reply(tmp_path, monkeypatch):
    replies = iter(
        [
            "Let me look around.",
            "RUN: echo done > out.txt",
            "Finished.",
            "COMPLETE",
        ]
    )
    calls = {"n": 0}

    def fake_reply(history):
        calls["n"] += 1
        return next(replies)

    monkeypatch.chdir(tmp_path)
    runner = headless_runner.HeadlessRunner(task="make a file", max_turns=10)
    runner._model_reply = fake_reply
    runner.run()
    assert calls["n"] == 4
    assert (tmp_path / "out.txt").read_text() == "done\n"


def test_headless_runner_stops_after_two_no_action_replies(tmp_path, monkeypatch):
    replies = iter(["First.", "Second."])
    calls = {"n": 0}

    def fake_reply(history):
        calls["n"] += 1
        return next(replies)

    monkeypatch.chdir(tmp_path)
    runner = headless_runner.HeadlessRunner(task="make a file", max_turns=10)
    runner._model_reply = fake_reply
    runner.run()
    assert calls["n"] == 2
    assert not (tmp_path / "out.txt").exists()


def test_headless_runner_no_continuation_when_disabled(tmp_path, monkeypatch):
    replies = iter(["First.", "Second."])
    calls = {"n": 0}

    def fake_reply(history):
        calls["n"] += 1
        return next(replies)

    monkeypatch.chdir(tmp_path)
    runner = headless_runner.HeadlessRunner(
        task="make a file", max_turns=10, max_continuations=0
    )
    runner._model_reply = fake_reply
    runner.run()
    assert calls["n"] == 1
    assert not (tmp_path / "out.txt").exists()


def test_headless_runner_main_rejects_missing_task(capsys):
    assert headless_runner.main(["--headless"]) == 1
    captured = capsys.readouterr()
    assert "--task or --task-file is required" in captured.out


def test_fallback_parse_extracts_prefixes():
    reply = (
        "READ: README.md\n"
        "CREATE: foo.txt\n"
        "EDIT: bar.py\n"
        "RUN: ls -la\n"
        "RUNTERM: echo hi\n"
        "SUBAGENT: file_finder: find config\n"
    )
    actions = headless_runner.HeadlessRunner._fallback_parse(reply)
    types = [a["type"] for a in actions]
    assert types == ["read", "create", "edit", "run", "runterm", "subagent"]
    assert actions[0]["target"] == "README.md"
    assert actions[5]["name"] == "file_finder: find config"


def test_execute_read_action_reads_existing_file(tmp_path):
    sample = tmp_path / "sample.txt"
    sample.write_text("hello")
    result = headless_runner._read_file(str(sample))
    assert "hello" in result


def test_execute_create_action_writes_file(tmp_path):
    target = tmp_path / "created.txt"
    result = headless_runner._create_file(str(target), "data")
    assert target.read_text() == "data"
    assert "Created" in result


def test_run_shell_blocks_dangerous_command():
    result = headless_runner._run_shell("rm -rf /")
    assert "Blocked" in result


def test_run_shell_runs_safe_command():
    result = headless_runner._run_shell("echo hi")
    assert "hi" in result


def test_xml_tool_calls_parse_with_tool_names_and_bodies():
    run = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call><function=RUN><parameter=command>pwd && ls -la"
        "</parameter></function></tool_call>",
    )
    assert [(a.kind, a.target) for a in run] == [("RUN", "pwd && ls -la")]

    read = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call><function=READ><parameter=path>records.txt"
        "</parameter></function></tool_call>",
    )
    assert [(a.kind, a.target) for a in read] == [("READ", "records.txt")]

    create = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call>CREATE: steps/01.txt\n<<<CONTENT\nstep 1 complete\nCONTENT",
    )
    assert [(a.kind, a.target, a.create_content) for a in create] == [
        ("CREATE", "steps/01.txt", "step 1 complete")
    ]

    edit = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call>EDIT: a.py\n<<<FIND\nold\n>>>FIND\n<<<REPLACE\nnew\n>>>REPLACE",
    )
    assert [(a.kind, a.target, a.edit_old, a.edit_new) for a in edit] == [
        ("EDIT", "a.py", "old", "new")
    ]


def test_xml_unnamed_parameter_with_redirect_is_a_run():
    actions = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call><function=RUN>"
        "<parameter=ls -la app.log 2>/dev/null; pwd</parameter>"
        "</function></tool_call>",
    )
    assert [(a.kind, a.target) for a in actions] == [
        (
            "RUN",
            "ls -la app.log 2>/dev/null; pwd",
        )
    ]


def test_create_action_executes_with_parsed_content(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    actions = headless_runner.HeadlessRunner._parse_actions(
        None,
        'CREATE: answers.json\n<<<CONTENT\n{"total_lines": 3}\nCONTENT',
    )
    assert actions[0].create_content == '{"total_lines": 3}'
    result = headless_runner._execute_action(actions[0])
    assert "Created" in result
    assert (tmp_path / "answers.json").read_text() == '{"total_lines": 3}'


def test_xml_shell_executor_alias_becomes_run():
    actions = headless_runner.HeadlessRunner._parse_actions(
        None,
        "<tool_call><function=shell_executor>"
        "<parameter=command>ls -la</parameter></function></tool_call>",
    )
    assert [(a.kind, a.target) for a in actions] == [("RUN", "ls -la")]


def test_create_body_in_unnamed_content_parameter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    xml = (
        "<tool_call><function=CREATE>"
        "<parameter=path>inventory_report.py</parameter>"
        "<parameter=<<<CONTENT\n"
        "from inventory import Inventory\n"
        "\n"
        "\n"
        "def summarize(inventory: Inventory) -> str:\n"
        '    return ", ".join(f"{name}:{qty}" for name, qty in sorted(inventory.items.items()))\n'
        "\n"
        "\n"
        "def bulk_add_report(inventory: Inventory, items: dict) -> dict:\n"
        "    before = dict(inventory.items)\n"
        "    inventory.bulk_add(items)\n"
        "    after = inventory.items\n"
        "    return {name: after.get(name, 0) - before.get(name, 0) for name in items}\n"
        "CONTENT</parameter></function></tool_call>"
    )
    actions = headless_runner.HeadlessRunner._parse_actions(None, xml)
    assert len(actions) == 1
    assert actions[0].kind == "CREATE"
    assert actions[0].target == "inventory_report.py"
    assert "def bulk_add_report" in actions[0].create_content
    assert "Created" in headless_runner._execute_action(actions[0])
    assert "def bulk_add_report" in (tmp_path / "inventory_report.py").read_text()


def test_xml_create_data_and_edit_old_new(tmp_path, monkeypatch):
    from headless_runner import HeadlessRunner, _execute_action

    monkeypatch.chdir(tmp_path)
    xml = (
        "<tool_call><function=CREATE>"
        "<parameter=path>inventory.py</parameter>"
        "<parameter=data><<<CONTENT\n"
        "class Inventory:\n"
        "    def __init__(self):\n"
        "        self.items = {}\n"
        "CONTENT</parameter></function></tool_call>"
        "<tool_call><function=EDIT>"
        "<parameter=path>inventory.py</parameter>"
        "<parameter=old>class Inventory:</parameter>"
        "<parameter=new>class Inventory:\n    def hello(self):\n        return 1</parameter>"
        "</function></tool_call>"
    )
    actions = HeadlessRunner._parse_actions(None, xml)
    assert [a.kind for a in actions] == ["CREATE", "EDIT"]
    assert _execute_action(actions[0]) == "Created inventory.py"
    assert _execute_action(actions[1]) == "Edited inventory.py"
    text = (tmp_path / "inventory.py").read_text()
    assert "def hello" in text
    assert "<<<CONTENT" not in text
    assert "CONTENT" not in text
