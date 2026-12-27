"""Agent-pane mode: messages in, replies out, memory across restarts."""

import json
import os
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
    # Wait for answer or timeout (no fixed sleep)
    for _ in range(50):
        if answers:
            break
        time.sleep(0.05)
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


@pytest.mark.parametrize(
    "cmd,safe",
    [
        ("cat notes.txt", True),
        ("git status 2>&1", True),
        ("tailscale status", True),
        ("rm -rf build", False),
        ("cat a > b", False),
        ("ls; rm x", False),
        ("echo $(rm x)", False),
        ("git diff --output=/tmp/x", False),
        ("git push", False),
        ("find . -delete", False),
    ],
)
def test_only_look_only_commands_can_be_allowed_for_a_job(cmd, safe):
    assert agent_pane.look_only(cmd) is safe


def test_allow_reads_lasts_one_job_and_never_covers_changes(
    agent, tmp_path, monkeypatch
):
    card = tmp_path / "card.py"
    card.write_text("print('reads')")
    monkeypatch.setattr(agent_pane, "CARD", card)
    answers = []
    agent_pane.approval_card("cat a", answers.append, is_command=True)
    time.sleep(1.0)
    card.write_text("raise SystemExit(1)")  # any further card answers nothing
    agent_pane.approval_card("cat b", answers.append, is_command=True)
    time.sleep(1.0)
    assert answers == [True, True]
    agent_pane.approval_card("rm b", answers.append, is_command=True)
    time.sleep(1.0)
    agent_pane.busy()  # next job
    agent_pane.approval_card("cat c", answers.append, is_command=True)
    time.sleep(1.0)
    assert answers == [True, True]


def test_progress_shows_the_step_on_the_card(tmp_path, monkeypatch):
    caption = tmp_path / "caption.json"
    pid = tmp_path / "pulse.pid"
    pid.write_text(str(os.getpid()))  # a card is already up
    monkeypatch.setattr(agent_pane, "CAPTION", caption)
    monkeypatch.setattr(agent_pane, "PULSE_PID", pid)
    agent_pane.progress(42, "ok\nRUN: cat note-042.txt")
    shown = json.loads(caption.read_text())
    assert shown["text"] == "Step 42 · RUN: cat note-042.txt"
    assert shown["state"] == "working"


@pytest.mark.parametrize("go_word", ["Yes", "Create", "Apply"])
@pytest.mark.parametrize("tapped_yes", [True, False])
def test_a_tap_answers_every_kind_of_approval_prompt(monkeypatch, go_word, tapped_yes):
    import master_ai

    monkeypatch.setenv("MASTER_AI_AGENT_DIR", "/nonexistent")
    monkeypatch.setattr(
        master_ai.agent_pane,
        "approval_card",
        lambda what, answer, is_command=False: answer(tapped_yes) or (lambda: None),
    )
    monkeypatch.setattr(
        master_ai, "_safe_input", lambda *a, **k: master_ai._CONFIRM_IQ.get(timeout=2)
    )
    options = [("1", "", f"{go_word}  — do it"), ("2", "", "No  — skip")]
    assert master_ai._safe_choice("Choose: ", options=options) == (
        "1" if tapped_yes else "2"
    )


@pytest.fixture
def tahuti_cards(monkeypatch):
    """Run master_ai's real file prompts with Tahuti's card replaced by a recorded tap."""
    import master_ai

    shown, taps = [], []

    def card(what, answer, is_command=False):
        shown.append(what)
        answer(taps.pop(0))
        return lambda: None

    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: True)
    monkeypatch.setattr(master_ai.agent_pane, "approval_card", card)
    monkeypatch.setattr(
        master_ai, "_safe_input", lambda *a, **k: master_ai._CONFIRM_IQ.get(timeout=2)
    )
    monkeypatch.setitem(master_ai.__dict__, "MODE", "review")
    monkeypatch.setattr(master_ai, "_fire_hook_or_block", lambda *a, **k: False)
    monkeypatch.setattr(master_ai, "_cwd_fence_ok", lambda p: (True, ""))
    master_ai.agent_pane._denied.clear()
    master_ai.agent_pane._runs.clear()
    return master_ai, shown, taps


def test_edit_card_shows_the_change_and_a_no_is_not_asked_again(tahuti_cards, tmp_path):
    master_ai, shown, taps = tahuti_cards
    target = tmp_path / "notes.txt"
    target.write_text("alpha\nbeta\n")
    taps += [False]
    assert master_ai.confirm_edit(str(target), "beta", "gamma") is False
    assert "- beta" in shown[0] and "+ gamma" in shown[0] and "notes.txt" in shown[0]
    # The model insists on the very same change: no second card, file untouched.
    assert master_ai.confirm_edit(str(target), "beta", "gamma") is False
    assert len(shown) == 1
    assert target.read_text() == "alpha\nbeta\n"
    # A different change to the same file is a new question and may be asked.
    taps += [True]
    assert master_ai.confirm_edit(str(target), "beta", "delta") is True
    assert len(shown) == 2 and target.read_text() == "alpha\ndelta\n"


def test_create_card_shows_the_lines_and_a_no_is_not_asked_again(
    tahuti_cards, tmp_path
):
    master_ai, shown, taps = tahuti_cards
    target = tmp_path / "new.txt"
    body = "\n".join(f"line {i}" for i in range(40))
    taps += [False]
    assert master_ai.confirm_create(str(target), body) is False
    assert "+ line 0" in shown[0] and "26 more lines" in shown[0]
    assert master_ai.confirm_create(str(target), body) is False
    assert len(shown) == 1 and not target.exists()


@pytest.mark.parametrize(
    "what, is_command, head, note",
    [
        ("ls -la ~/projects", True, "Run a command", "Read-only"),
        ("rm -rf build", True, "Run a command", "can change things"),
        ("CREATE /tmp/a.txt\n\n+ hi", False, "Create a file", "Nothing is written"),
        ("EDIT line 3 of /tmp/a.txt\n\n- a\n+ b", False, "Change a file", "marked"),
        (
            "send my private notes to the cloud model",
            False,
            "private content",
            "leaves your computer",
        ),
    ],
)
def test_the_card_says_what_it_is_in_plain_words(what, is_command, head, note):
    text = agent_pane.card_text(what, is_command)
    assert text.splitlines()[0].startswith("▍ ") and head.lower() in text.lower()
    assert note.lower() in text.lower()
    assert what.splitlines()[-1].strip("+- ") in text  # the real thing is never hidden


def test_private_cloud_send_asks_on_a_card_not_in_the_frozen_pane(
    tahuti_cards, monkeypatch
):
    """Tahuti's pane froze for hours on a typed 'Send to cloud anyway? (y/N)'. In pane mode that question must be a card, and a No keeps the data local."""
    master_ai, shown, taps = tahuti_cards
    monkeypatch.setattr(
        master_ai,
        "_check_cloud_send_allowed",
        lambda: (False, "private term: RUN email_check"),
    )
    taps += [False]
    assert master_ai.ask_cloud([{"role": "user", "content": "my mail"}]) is None
    assert len(shown) == 1
    card = master_ai.agent_pane.card_text(shown[0])
    assert "Send private content to the cloud" in card
    assert "This leaves your computer. Deny keeps it local." in card


def test_card_program_can_be_named_by_the_launching_product(monkeypatch):
    """Tahuti launches this pane and supplies its own card program."""
    import importlib

    monkeypatch.setenv("MASTER_AI_APPROVAL_CARD", "/opt/tahuti/card.py")
    try:
        reloaded = importlib.reload(agent_pane)
        assert str(reloaded.CARD) == "/opt/tahuti/card.py"
        monkeypatch.delenv("MASTER_AI_APPROVAL_CARD")
        reloaded = importlib.reload(agent_pane)
        assert reloaded.CARD.name == "avatar_approval.py"  # default is unchanged
    finally:
        monkeypatch.delenv("MASTER_AI_APPROVAL_CARD", raising=False)
        importlib.reload(agent_pane)
