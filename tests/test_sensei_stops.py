"""Why Sensei stopped in the middle of work (thread of 2026-12-21).

Each test replays one fault from that thread through the public entry points.
"""

import json
import time
from pathlib import Path

import pytest

import dispatch
import harness_faults
import idle_reflect as ir
import master_ai
import reply_bodies

FILE = """import json


def load(path):
    try:
        return json.loads(path)
    except Exception:
        return None


def save(path):
    try:
        path.write()
    except Exception:
        return None


def drop(path):
    try:
        path.unlink()
    except Exception:
        return None


def move(path):
    try:
        path.rename()
    except Exception:
        return None


def stat(path):
    try:
        return path.stat()
    except Exception:
        return None
"""


@pytest.fixture(autouse=True)
def auto_mode(monkeypatch):
    monkeypatch.setattr(master_ai, "MODE", "auto")


@pytest.fixture
def acted(monkeypatch):
    """Record what a reply makes Sensei do, without doing any of it."""
    seen = {"create": [], "edit": [], "run": [], "remember": []}

    def record(kind):
        def _confirm(*args):
            seen[kind].append(args if len(args) > 1 else args[0])
            return True

        return _confirm

    for kind in seen:
        monkeypatch.setattr(master_ai, f"confirm_{kind}", record(kind))
    return seen


def reply(text):
    history = [{"role": "system", "content": "s"}]
    result = master_ai.process_reply(text, history, continue_after_tools=True)
    return result, history[-1]["content"]


def create(path, body):
    return f"CREATE: {path}\n<<<CONTENT\n{body}\n>>>CONTENT"


# ── the file on disk is the file the model wrote ─────────────────────────
def test_repeated_lines_in_a_file_are_kept(acted, tmp_path):
    target = tmp_path / "vault_core.py"
    reply("Writing it.\n" + create(target, FILE))
    assert acted["create"] == [(str(target), FILE)]


def test_a_real_stuck_loop_in_the_models_own_words_is_still_cut():
    looped = "\n".join(["I will check the log again now."] * 40)
    assert dispatch._truncate_repeated_lines(looped).count("check the log") < 5


def test_directives_inside_a_file_are_not_run(acted, tmp_path):
    body = "# Notes\nRUN: touch /tmp/never\nREAD: ~/.ssh/id_rsa\nREMEMBER: nope nope\n"
    reply(create(tmp_path / "notes.md", body))
    assert acted["create"] == [(str(tmp_path / "notes.md"), body)]
    assert acted["run"] == [] and acted["remember"] == []


def test_directives_inside_an_unfinished_file_are_not_run(acted, tmp_path):
    result, note = reply(
        f"CREATE: {tmp_path}/a.md\n<<<CONTENT\n# Notes\nRUN: touch /tmp/never\n"
    )
    assert result is None and acted["run"] == [] and acted["create"] == []
    assert note.startswith("[Directive repair]")


def test_edit_bodies_are_exact(acted, tmp_path, monkeypatch):
    target = tmp_path / "a.py"
    target.write_text(FILE)
    monkeypatch.setattr(master_ai, "_TURN_READ_PATHS", {str(target)}, raising=False)
    reply(
        f"EDIT: {target}\n<<<FIND\n{FILE}\n>>>FIND\n<<<REPLACE\n{FILE}# end\n>>>REPLACE"
    )
    assert acted["edit"] == [(str(target), FILE, FILE + "# end")]


@pytest.fixture
def edit(acted, tmp_path, monkeypatch):
    target = tmp_path / "a.py"
    target.write_text(FILE)
    monkeypatch.setattr(master_ai, "_TURN_READ_PATHS", {str(target)}, raising=False)

    def send(*pairs):
        return reply(
            "\n".join(
                f"EDIT: {target}\n<<<FIND\n{old}\n>>>FIND\n<<<REPLACE\n{new}\n>>>REPLACE"
                for old, new in pairs
            )
        )

    return send


@pytest.mark.parametrize(
    "old,new",
    [
        ("        path.unlink()", "        path.unlink(missing_ok=True)"),
        ("def stat(path):\n    try:", "def info(path):\n    try:"),
        ("import json\n", ""),
    ],
)
def test_ordinary_edits_are_accepted(acted, edit, old, new):
    edit((old, new))
    assert [e[1:] for e in acted["edit"]] == [(old, new)]


def test_an_edit_that_breaks_the_file_is_refused_with_the_broken_line(acted, edit):
    result, note = edit(("        path.unlink()", "        path.unlink("))
    assert result is None and acted["edit"] == []
    assert "would leave the file broken" in note and "path.unlink(" in note


def test_later_edits_build_on_earlier_ones(acted, edit):
    edit(
        ("def stat(path):", "def stat(path, extra=1):"),
        ("extra=1):", "extra=2):"),
    )
    assert len(acted["edit"]) == 2


def test_following_the_edit_repair_note_works(acted, edit, tmp_path):
    _, note = reply(f"EDIT: {tmp_path}/a.py")
    example = note[note.index("EDIT: /") : note.index(">>>REPLACE\n\n") + 10]
    reply(example)
    assert len(acted["edit"]) == 1


def test_fenced_file_keeps_repeated_lines(acted, tmp_path):
    reply(f"CREATE: {tmp_path}/a.py\n```python\n{FILE}```")
    ((_, body),) = acted["create"]
    assert body.count("try:") == FILE.count("try:")
    compile(body, "a.py", "exec")


def test_a_written_file_is_not_repeated_in_the_message(acted, tmp_path, capsys):
    reply("Writing it.\n" + create(tmp_path / "a.py", FILE))
    shown = capsys.readouterr().out
    assert "Writing it." in shown and "json.loads" not in shown


def test_command_after_a_file_still_runs(acted, tmp_path):
    reply(create(tmp_path / "a.py", FILE) + "\nRUN: echo done")
    assert acted["run"] == ["echo done"]


# ── commands ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "raw,ran",
    [
        ("ls -la /tmp</br>", "ls -la /tmp"),
        ("ls -la /tmp<br/>", "ls -la /tmp"),
        ("cat /tmp/a.py</\uff5cDSML\uff5c parameter>", "cat /tmp/a.py"),
        ("echo '<b>hi</b>'", "echo '<b>hi</b>'"),
        ('echo "one<br>"', 'echo "one<br>"'),
    ],
)
def test_stray_markup_after_a_command_is_dropped(acted, raw, ran):
    reply(f"RUN: {raw}")
    assert acted["run"] == [ran]


def test_a_typo_is_sent_back_to_be_fixed_not_called_dangerous():
    result, note = reply("RUN: ls (tmp")
    assert result is None
    assert "Command: ls (tmp" in note
    assert "NOT a safety block" in note and "This was a SAFETY block" not in note


def test_a_failed_command_is_worked_on_not_closed(tmp_path):
    result, note = reply(f"RUN: python3 {tmp_path}/missing.py")
    assert result is None
    assert note.startswith("[TOOL FAILED]") and "The task is not over" in note


def test_a_reported_typo_is_not_blamed_on_the_next_file(tmp_path, monkeypatch):
    reply("RUN: ls (tmp")
    monkeypatch.setattr(master_ai, "confirm_create", lambda *_a: False)
    _, note = reply(create(tmp_path / "a.txt", "hello"))
    assert "ls (tmp" not in note


def test_a_real_refusal_still_says_stop():
    _, note = reply("RUN: rm -rf /")
    assert "This was a SAFETY block" in note


# ── native tool calls ────────────────────────────────────────────────────
def invoke(name, mark="", **params):
    inner = "".join(
        f'<{mark}parameter name="{k}" string="true">{v}</{mark}parameter>\n'
        for k, v in params.items()
    )
    return f'<{mark}calls>\n<{mark}invoke name="{name}">\n{inner}</{mark}invoke>\n</{mark}calls>'


DSML = "\uff5cDSML\uff5c "


@pytest.mark.parametrize("mark", ["", DSML])
def test_bash_calls_run(acted, mark):
    reply(invoke("Bash", mark, command="ls -la", description="List files"))
    assert acted["run"] == ["ls -la"]


@pytest.mark.parametrize("mark", ["", DSML])
def test_write_calls_create_the_exact_file(acted, tmp_path, mark):
    if not mark:
        text = invoke("Write", file_path=tmp_path / "a.py", content=FILE)
        text = text.replace("<calls>\n", "").replace("\n</calls>", "")
    else:
        text = invoke("Write", mark, file_path=tmp_path / "a.py", content=FILE)
    reply(text)
    assert acted["create"] == [(str(tmp_path / "a.py"), FILE.strip("\n"))]


def test_edit_calls_edit(acted, edit, tmp_path):
    old, new = "        path.unlink()", "        path.unlink(missing_ok=True)"
    reply(
        invoke(
            "Edit", DSML, file_path=tmp_path / "a.py", old_string=old, new_string=new
        )
    )
    assert acted["edit"] == [(str(tmp_path / "a.py"), old, new)]


def test_grep_calls_search_with_the_pattern_quoted(acted):
    reply(invoke("Grep", DSML, pattern="a b; rm x", path="/tmp/my dir"))
    assert acted["run"] == ["grep -rnE -e 'a b; rm x' '/tmp/my dir' | head -100"]


# ── repair notes ─────────────────────────────────────────────────────────
def test_following_the_repair_note_works(acted, tmp_path):
    """The example in the note must itself be a reply Sensei accepts."""
    target = tmp_path / "a.txt"
    _, note = reply(f"CREATE: {target}")
    example = note[note.index("CREATE: ") : note.index(">>>CONTENT") + 10]
    reply(example)
    assert [p for p, _ in acted["create"]] == [str(target)]


def test_broken_code_note_shows_the_broken_line(acted, tmp_path):
    result, note = reply(create(tmp_path / "a.py", "x = 1\ny = (2\nz = 3\n"))
    assert result is None and acted["create"] == []
    assert "y = (2" in note and "REMEMBER" not in note


# ── thinking and cut-off replies ─────────────────────────────────────────
@pytest.fixture
def go_lane(monkeypatch):
    """The OpenCode Go lane with scripted responses in place of the network."""
    sent, script = [], []

    def fake(req, timeout):
        sent.append(json.loads(req.data))
        content, thinking, finish = script.pop(0)
        message = {"content": content, "reasoning_content": thinking}
        return {"choices": [{"message": message, "finish_reason": finish}]}

    monkeypatch.setattr(master_ai, "_chat_completion_raw", fake)
    monkeypatch.setattr(master_ai, "_opencode_go_key", lambda: "test-key")
    monkeypatch.setattr(master_ai, "_cloud_allowed", lambda *_a: True)
    monkeypatch.setattr(master_ai, "_tombstone_is_dead", lambda *_a: False)
    return sent, script


def ask_go(messages, **_kw):
    return master_ai._ask_opencode_go(messages, "test-model", "test")


ASK = [{"role": "user", "content": "write the file"}]


def test_running_out_of_room_while_thinking_retries_with_more_room(go_lane):
    sent, script = go_lane
    script += [("", "maybe `CREATE: /path`?", "length"), ("RUN: ls", "", "stop")]
    assert master_ai._ask_for_an_answer(ask_go, ASK, "opencode-go") == "RUN: ls"
    assert sent[1]["max_tokens"] > sent[0]["max_tokens"]


def test_thinking_is_never_returned_as_the_reply(go_lane):
    sent, script = go_lane
    script += [("", "maybe `CREATE: /path`?", "stop")] * 2
    assert master_ai._ask_for_an_answer(ask_go, ASK, "opencode-go") is None
    assert len(sent) == 2
    assert "thinking only" in master_ai._LAST_CLOUD_ERROR


def test_a_second_try_after_thinking_only_is_used(go_lane):
    _, script = go_lane
    script += [("", "hmm", "stop"), ("Done.", "", "stop")]
    assert master_ai._ask_for_an_answer(ask_go, ASK, "opencode-go") == "Done."


def test_a_cut_off_reply_is_recorded_as_cut_off(go_lane):
    _, script = go_lane
    script += [("half a fi", "", "length"), ("whole", "", "stop")]
    ask_go(ASK)
    assert master_ai._LAST_FINISH_REASON == "length"
    ask_go(ASK)
    assert master_ai._LAST_FINISH_REASON == "stop"


@pytest.mark.parametrize("cut", range(40, len(FILE), 37))
def test_a_file_cut_anywhere_is_joined_back_exactly(acted, tmp_path, cut):
    whole = create(tmp_path / "a.py", FILE)
    head = reply_bodies.trim_to_line(whole[: whole.index(FILE) + cut])
    more = whole[len(head) + 1 :]
    reply(reply_bodies.splice(head, more))
    assert acted["create"] == [(str(tmp_path / "a.py"), FILE)]


def test_a_continuation_that_restarts_the_file_replaces_the_cut_copy(acted, tmp_path):
    whole = create(tmp_path / "a.py", FILE)
    reply(reply_bodies.splice(whole[:150], "Here it is.\n" + whole))
    assert acted["create"] == [(str(tmp_path / "a.py"), FILE)]


def test_prose_continuations_are_joined_as_paragraphs():
    assert reply_bodies.splice("One.", "Two.") == "One.\n\nTwo."


# ── the learning loop ────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "junk",
    [
        "...",
        "` line? The REMEMBER line maybe parsed as content",
        "use `CREATE",
        "Is it path? maybe",
    ],
)
def test_scraps_of_thinking_are_not_saved_as_lessons(tmp_path, monkeypatch, junk):
    memory = tmp_path / "memory"
    monkeypatch.setattr(master_ai, "MEMORY_FILE", memory)
    assert master_ai.confirm_remember(junk) is False
    assert not memory.exists()


def test_a_real_lesson_is_still_saved(tmp_path, monkeypatch):
    memory = tmp_path / "memory"
    monkeypatch.setattr(master_ai, "MEMORY_FILE", memory)
    master_ai.confirm_remember("Run `pytest -q` from the repo root")
    assert "repo root" in memory.read_text()


def write_log(path, ages, message):
    stamp = "%Y-%m-%d %I:%M:%S %p"
    lines = [
        f"[{time.strftime(stamp, time.localtime(time.time() - a))}] {message}"
        for a in ages
    ]
    path.write_text("\n".join(lines) + "\n")


FAULT = "DIRECTIVE_REPAIR_MALFORMED_CREATE: ['/x/vault_core.py']"
HOUR = 3600


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def test_a_fault_that_keeps_coming_back_reaches_the_review_inbox(home):
    log = home / "master.log"
    write_log(log, [30 * HOUR, 20 * HOUR, 2 * HOUR], FAULT)
    (fid,) = ir.fault_pass(log)
    (found,) = ir.list_findings()
    assert (found.id, found.kind) == (fid, "sensei")
    assert "3 times in 3 session" in found.reason
    assert ir.fault_pass(log) == []  # already waiting, not announced again


def test_one_off_and_old_and_test_events_are_not_faults(home):
    log = home / "master.log"
    write_log(log, [20 * HOUR, 2 * HOUR], FAULT)
    assert ir.fault_pass(log) == []
    write_log(log, [200 * HOUR, 190 * HOUR, 180 * HOUR], FAULT)
    assert ir.fault_pass(log) == []
    write_log(
        log,
        [30 * HOUR, 20 * HOUR, 2 * HOUR],
        "CHAIN_CONTINUATION_STOP: turns=3 model=testmodel",
    )
    assert ir.fault_pass(log) == []


def test_a_dismissed_fault_stays_quiet_until_it_happens_again(home):
    log = home / "master.log"
    write_log(log, [30 * HOUR, 20 * HOUR, 2 * HOUR], FAULT)
    (fid,) = ir.fault_pass(log)
    assert ir.drop_finding(fid)
    assert ir.fault_pass(log) == [] and ir.list_findings() == []
    later = time.time() + 40 * HOUR
    write_log(log, [-5 * HOUR, -15 * HOUR, -25 * HOUR], FAULT)
    assert ir.fault_pass(log, now=later) == [fid]


def test_faults_are_found_even_when_the_model_is_down(home, monkeypatch):
    log = home / "master.log"
    write_log(log, [30 * HOUR, 20 * HOUR, 2 * HOUR], FAULT)
    monkeypatch.setattr(master_ai, "LOG_FILE", log)

    def down(*_a, **_k):
        raise RuntimeError("no model")

    monkeypatch.setattr(ir, "reflect_pass", down)
    monkeypatch.setattr(ir, "review_due", lambda *_a: False)
    assert len(master_ai._idle_reflect_pass(announce=False).reviews) == 1


def test_missing_log_is_not_an_error(tmp_path):
    assert harness_faults.recurring(tmp_path / "none.log", time.time()) == []
