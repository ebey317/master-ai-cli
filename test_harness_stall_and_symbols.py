"""Two faults seen live on 2026-12-16 while Sensei was given a review task."""

import pytest

import dispatch
import master_ai


@pytest.mark.parametrize(
    "narrative",
    [
        "Now I have both diffs fully. Appending the read-only review findings to "
        "HANDOFF.md. Appending findings to HANDOFF.md now.",
        "Preparing the read-only review — fetching the full diffs now.\n"
        "Reviewing 5870ac3 and af03d6a now — pulling both diffs and compiling the section.",
    ],
)
def test_gerund_announcement_is_a_stall(narrative):
    assert dispatch._announces_without_acting(narrative)


@pytest.mark.parametrize(
    "narrative",
    [
        "Everything is working now.",
        "Nothing is failing now.",
        "Logging is enabled now.",
        "Appending worked and the file is saved now.",
        "Should I start appending the findings now?",
        "The review found two bugs.",
    ],
)
def test_real_answers_are_not_stalls(narrative):
    assert not dispatch._announces_without_acting(narrative)


def test_capitalized_words_are_not_code_symbols():
    text = "Task from Claude at Lijah's direction. Sensei, append to HANDOFF.md. Read the Commits."
    found = master_ai._extract_target_symbols(text, ignored_symbols={"handoff"})
    assert not {"Task", "Claude", "Lijah", "Sensei", "Read", "Commits"} & set(found)


def test_real_code_symbols_are_still_found():
    text = "explain HelpNowCore, CLOUD_SYSTEM, process_reply and class Config"
    found = master_ai._extract_target_symbols(text)
    assert {"HelpNowCore", "CLOUD_SYSTEM", "process_reply", "Config"} <= set(found)


def test_natural_language_starting_with_task_is_not_a_task_command(monkeypatch):
    monkeypatch.setattr(master_ai, "load_tasks", lambda: [])
    monkeypatch.setattr(master_ai, "save_tasks", lambda t: None)
    assert master_ai.handle_task_cmd("Task from Claude: review commit 5870ac3") is False
    assert master_ai.handle_task_cmd("tasks") is True


def test_main_loop_only_swallows_real_task_commands():
    import inspect

    src = inspect.getsource(master_ai.main)
    assert "and handle_task_cmd(cmd):" in src
    assert "handle_task_cmd(cmd)\n            continue" not in src


def test_write_target_file_is_not_read_or_questioned(tmp_path):
    big = tmp_path / "HANDOFF.md"
    big.write_text("\n".join(f"line {i}" for i in range(1200)))
    text = (
        "Review commit 5870ac3 with git show. Then append your findings, with file "
        f"and line, to {big} under a new heading."
    )
    ctx, meta = master_ai.auto_inject_context(text)
    assert meta["big_file_no_symbol_match"] == []
    assert str(big) not in ctx


def test_file_to_read_is_still_flagged(tmp_path):
    big = tmp_path / "HANDOFF.md"
    big.write_text("\n".join(f"line {i}" for i in range(1200)))
    ctx, meta = master_ai.auto_inject_context(f"review {big}")
    assert meta["big_file_no_symbol_match"] == [big]


def test_meta_gets_time_to_reason_and_retries_can_reach_it():
    import inspect

    import longjob

    assert inspect.signature(master_ai._ask_meta).parameters["timeout"].default >= 180
    # A retry that fires while the provider is still paused is never sent.
    assert longjob.RETRY_DELAYS[2] > master_ai._META_TIMEOUT_PAUSE_S


def _edit_reply(path):
    return (
        f"EDIT: {path}\n<<<FIND\nold line\n>>>FIND\n<<<REPLACE\nnew line\n>>>REPLACE\n"
    )


def _run_edit(monkeypatch, path):
    calls = []
    monkeypatch.setattr(
        master_ai, "confirm_edit", lambda p, f, r: calls.append(p) or True
    )
    history = []
    dispatch.process_reply(
        _edit_reply(path), history, streamed=True, continue_after_tools=True
    )
    repaired = any("not READ this turn" in str(m.get("content", "")) for m in history)
    return calls, repaired


def test_edit_after_a_read_in_an_earlier_step_is_allowed(tmp_path, monkeypatch):
    f = tmp_path / "notes.md"
    f.write_text("old line\n")
    master_ai._reset_turn_verify_state()
    master_ai._mark_turn_path_read(str(f))  # READ happened in an earlier step
    calls, repaired = _run_edit(monkeypatch, f)
    assert not repaired
    assert calls == [str(f)]


def test_edit_with_no_read_this_turn_is_still_blocked(tmp_path, monkeypatch):
    f = tmp_path / "notes.md"
    f.write_text("old line\n")
    master_ai._reset_turn_verify_state()
    calls, repaired = _run_edit(monkeypatch, f)
    assert repaired
    assert calls == []


def test_cut_off_read_says_so_and_how_to_see_the_end(tmp_path):
    f = tmp_path / "big.md"
    f.write_text("\n".join(f"line {i}" for i in range(1, 3001)))
    master_ai._reset_turn_verify_state()
    history = []
    dispatch.process_reply(
        f"READ: {f}\n", history, streamed=True, continue_after_tools=True
    )
    fed_back = "\n".join(str(m.get("content", "")) for m in history)
    assert "TRUNCATED" in fed_back
    assert f"READ: {f}:2940-3000" in fed_back


@pytest.mark.parametrize(
    "template",
    [
        "Write it now with one RUN that appends (cat >> {p} <<'EOF' ... EOF) under a heading.",
        "Read SPEC.md, then finish by appending your report to {p} under a heading.",
        "Keep writing notes into {p} as you go.",
    ],
)
def test_write_target_wordings_seen_live_are_not_read(tmp_path, template):
    big = tmp_path / "HANDOFF.md"
    big.write_text("\n".join(f"line {i}" for i in range(1200)))
    ctx, meta = master_ai.auto_inject_context(template.format(p=big))
    assert meta["big_file_no_symbol_match"] == []
    assert str(big) not in ctx


@pytest.mark.parametrize(
    "text,bare",
    [
        ("look at pupil.html", True),
        ("~/projects/master-ai-live/stt_server.py", True),
        ("what's in HANDOFF.md?", True),
        (
            "Use RUN with grep on ~/projects/master-ai-live/pupil.html to find every "
            "fetch( URL and list anything the inventory is missing",
            False,
        ),
        ("Review the error handling in dispatch.py and fix the retry bug", False),
    ],
)
def test_only_a_bare_file_mention_stops_to_ask(text, bare):
    assert master_ai._is_bare_file_mention(text) is bare


def _reply_repairs(reply, monkeypatch):
    ran = []
    monkeypatch.setattr(
        master_ai,
        "run_command",
        lambda *a, **k: ran.append(a) or master_ai.run_command.__class__,
    )
    history = []
    dispatch.process_reply(reply, history, streamed=True, continue_after_tools=True)
    repair = [
        m["content"]
        for m in history
        if "inside a sentence" in str(m.get("content", ""))
    ]
    return repair


def test_command_buried_in_a_sentence_gets_a_repair(monkeypatch):
    # Verbatim shape from Muse Spark 1.3 on 2026-12-16.
    reply = (
        "Inventorying the fork vendor tree first. RUN find "
        "/home/elijah/master-ai-webui-fork/static/vendor -maxdepth 3 -type f | sort # done."
    )
    repair = _reply_repairs(reply, monkeypatch)
    assert repair and "`RUN: <argument>`" in repair[0]


@pytest.mark.parametrize(
    "reply",
    [
        "I'll run the tests after you approve.",
        "The RUN directive executes shell commands.",
        "Done. READ results show the file is fine.",
    ],
)
def test_prose_about_commands_is_not_a_buried_command(reply):
    assert dispatch._INLINE_DIRECTIVE_RE.search(reply) is None
