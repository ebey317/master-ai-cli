"""Agent-pane mode: messages in, replies out, memory across restarts."""

import json
import time

import pytest

import agent_pane


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTER_AI_AGENT_DIR", str(tmp_path))
    monkeypatch.setattr(agent_pane, "_pending", None)
    agent_pane.busy()
    (tmp_path / "inbox").mkdir()
    return tmp_path


def _send(root, name, text):
    (root / "inbox" / name).write_text(json.dumps({"text": text}))


def test_message_waits_until_idle_then_reply_is_written(agent):
    history, typed = [], []
    _send(agent, "a.json", "find\ntrailer lots")
    assert not agent_pane.deliver_one(history, typed.append)  # still busy
    agent_pane.idle(history)
    assert agent_pane.deliver_one(history, typed.append)
    assert typed == ["find trailer lots"]
    assert not (agent / "inbox" / "a.json").exists()
    history += [
        {"role": "user", "content": "find trailer lots"},
        {"role": "assistant", "content": "Found three."},
    ]
    agent_pane.idle(history)
    assert json.loads((agent / "outbox" / "a.json").read_text()) == {
        "reply": "Found three."
    }


def test_an_older_answer_is_never_repeated_as_the_reply(agent):
    history = [{"role": "assistant", "content": "old answer"}]
    agent_pane.idle(history)
    _send(agent, "b.json", "status")
    agent_pane.deliver_one(history, lambda _t: None)
    agent_pane.idle(history)
    assert json.loads((agent / "outbox" / "b.json").read_text()) == {"reply": ""}


def test_conversation_survives_a_restart(agent):
    agent_pane.idle(
        [
            {"role": "system", "content": "boot"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
    )
    fresh = []
    assert agent_pane.restore(fresh) == 2
    assert [m["content"] for m in fresh] == ["hi", "hello"]


def test_stop_cancels_work_in_hand_and_says_so(agent):
    history, cancelled = [], []
    agent_pane.idle(history)
    _send(agent, "c.json", "long job")
    agent_pane.deliver_one(history, lambda _t: None)
    (agent / "stop").touch()
    assert agent_pane.check_stop(lambda: cancelled.append(1))
    history.append({"role": "assistant", "content": "half an answer"})
    agent_pane.idle(history)
    assert not agent_pane.check_stop(lambda: cancelled.append(2))
    assert cancelled == [1] and not (agent / "stop").exists()
    assert json.loads((agent / "outbox" / "c.json").read_text()) == {
        "reply": "Stopped."
    }


@pytest.mark.parametrize(
    "script,expected",
    [
        ("print('once')", [True]),
        ("print('deny')", [False]),
        ("raise SystemExit(1)", []),  # a broken card approves nothing
        ("print('always')", []),
    ],
)
def test_only_a_real_tap_answers_the_question(tmp_path, monkeypatch, script, expected):
    card = tmp_path / "card.py"
    card.write_text(script)
    monkeypatch.setattr(agent_pane, "CARD", card)
    answers = []
    close = agent_pane.approval_card("tailscale status", answers.append)
    time.sleep(1.0)
    close()
    assert answers == expected


def test_same_command_is_not_asked_about_forever(agent):
    cmd = "ssh -o BatchMode=yes host echo hi"
    assert agent_pane.repeat_refusal(cmd) is None
    assert agent_pane.repeat_refusal(cmd + " 2>&1") is None
    assert agent_pane.repeat_refusal(cmd)[1] is False  # refused, no card
    assert agent_pane.repeat_refusal(cmd)[1] is True  # insisting: cut it off
    agent_pane.busy()  # a new request starts clean
    assert agent_pane.repeat_refusal(cmd) is None
    agent_pane.denied(cmd)
    assert "said no" in agent_pane.repeat_refusal(cmd)[0]


@pytest.mark.parametrize(
    "cmd,needs_terminal",
    [
        ("ssh -o ConnectTimeout=5 -o BatchMode=yes 100.64.0.1 echo connected", False),
        ("ssh -oBatchMode=yes -p 8022 host uptime 2>&1", False),
        ("ssh host", True),
        ("ssh -o BatchMode=yes host", True),
        ("ssh -t -o BatchMode=yes host top", True),
        ("ssh host uptime", True),  # may stop to ask for a password
    ],
)
def test_ssh_that_cannot_prompt_keeps_its_output(cmd, needs_terminal):
    import master_ai

    assert bool(master_ai._looks_interactive_run(cmd)) is needs_terminal
