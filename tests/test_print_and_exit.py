"""No terminal window is needed to run a command that prints and exits.

2026-12-24, 3:08 PM live: Sensei asked to run
    find ~/.master_ai_skills ... -iname '*brain*' ... | head -20
eleven times in two minutes and every one was refused with RUNTERM-NO-WINDOWS.
"b-rain" matched the screen-animation word "rain", so a plain search was
treated as an animation that needs its own window, and windows are off.

Lijah: route around it, so a terminal is not needed. Claude Code's own shell
runs everything captured, with no keyboard and a time limit, and Sensei's
run_command already does the same. So:
  - a "visual" word only counts in the program being run, never in its
    arguments (what find or grep is looking for);
  - a command that waits for a live screen is rewritten to the form the tool
    itself documents for printing once and exiting, and run captured;
  - only what has no such form (an editor, a login shell, an animation) is
    still refused, and nothing ever opens a window.
"""

import pytest

import master_ai

# The command from the 12-24 15:08 log, as Sensei sent it.
REAL_FIND = (
    "find /home/elijah/.master_ai_skills -maxdepth 2 -type d \\( -iname '*think*' "
    "-o -iname '*brain*' -o -iname '*idea*' -o -iname '*reason*' \\) "
    "2>/dev/null | head -20"
)


def _wire(monkeypatch):
    calls = {"run": [], "spawn": [], "blocked": []}
    monkeypatch.setattr(master_ai, "_agent_pane_active", lambda: False)
    monkeypatch.setattr(
        master_ai, "confirm_run", lambda c: calls["run"].append(c) or "ran"
    )
    monkeypatch.setattr(master_ai, "_agent_repeat_blocked", lambda *a: False)
    monkeypatch.setattr(master_ai, "_desktop_launch_from_command", lambda c: None)
    monkeypatch.setattr(
        master_ai, "_launch_desktop_argv", lambda *a, **k: calls["spawn"].append(a)
    )
    monkeypatch.setattr(
        master_ai.subprocess, "Popen", lambda *a, **k: calls["spawn"].append(a)
    )
    monkeypatch.setattr(
        master_ai, "_record_blocked_action", lambda *a: calls["blocked"].append(a)
    )
    return calls


def test_the_real_find_from_12_24_runs_with_its_output_kept(monkeypatch):
    assert not master_ai._looks_interactive_run(REAL_FIND)
    assert master_ai._split_run_policy(REAL_FIND) == ([REAL_FIND], [])
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm(REAL_FIND) == "ran"
    assert calls["run"] == [REAL_FIND] and calls["blocked"] == []


@pytest.mark.parametrize(
    "cmd",
    [
        "grep -rn 'make it rain' ~/notes",
        "find . -name '*brain*'",
        "cat ~/projects/terrain/animation_notes.txt",
        "ls ~/Pictures/matrix-wallpapers",
        "python3 brain_dump.py",
        "git log --oneline -- docs/fullscreen.md",
    ],
)
def test_a_visual_word_in_what_a_command_reads_or_searches_does_not_count(cmd):
    assert not master_ai._is_visual_command_part(cmd)
    assert not master_ai._looks_interactive_run(cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "python3 ~/scripts/matrix_rain.py",
        "bash ~/scripts/rain.sh",
        "timeout 30 python3 rainbow_wave.py",
        "node ./screensaver.js",
        "./terminal_effect --demo",
        "bash -c 'python3 animation_demo.py'",
    ],
)
def test_a_program_that_animates_the_screen_is_still_recognised(cmd):
    assert master_ai._is_visual_command_part(cmd)


def test_a_user_saying_brain_is_not_asking_for_an_animation():
    assert not master_ai._mentions_visual_word("where is my brain 🧠 layer")
    assert master_ai._mentions_visual_word("make it rain on the screen")
    assert master_ai._mentions_visual_word("show a matrix animation")


# What each tool documents for printing once and exiting:
#   top -b -n 1          procps top(1): batch mode, one iteration
#   tail -n 50 FILE      coreutils tail: the last lines, without following
#   man -P cat PAGE      man(1): use cat as the pager
#   cat FILE             what a pager shows, printed
#   watch CMD -> CMD     watch(1) runs CMD through sh -c; once is CMD itself
#   ssh -o BatchMode=yes ssh_config(5): never stop to ask for a password
@pytest.mark.parametrize(
    "cmd,runs_as",
    [
        ("grep -ri foo ~/Mail | less", "grep -ri foo ~/Mail"),
        ("git log --stat | less -R", "git log --stat"),
        ("ps aux | more | grep python", "ps aux | grep python"),
        ("tail -f ~/scripts/master.log", "tail -n 50 ~/scripts/master.log"),
        ("tail -fn 200 ~/scripts/master.log", "tail -n 200 ~/scripts/master.log"),
        ("tail -F log.txt | grep ERROR", "tail -n 50 log.txt | grep ERROR"),
        ("tail --follow=name app.log", "tail -n 50 app.log"),
        ("cd ~/scripts && tail -f master.log", "cd ~/scripts && tail -n 50 master.log"),
        ("htop", "top -b -n 1 | head -n 40"),
        ("top", "top -b -n 1 | head -n 40"),
        ("watch -n 2 'nvidia-smi'", "nvidia-smi"),
        ("watch df -h", "df -h"),
        ("less ~/notes.txt", "cat ~/notes.txt"),
        ("more +5 README.md", "cat README.md"),
        ("man tmux", "man -P cat tmux"),
        ("ssh host uptime", "ssh -o BatchMode=yes host uptime"),
    ],
)
def test_a_command_that_waits_for_a_screen_runs_in_its_printing_form(
    monkeypatch, cmd, runs_as
):
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm(cmd) == "ran"
    assert calls["run"] == [runs_as]
    assert calls["spawn"] == [] and calls["blocked"] == []


@pytest.mark.parametrize(
    "cmd",
    [
        "sqlite3 ~/.hermes/state.db 'select count(*) from sessions'",
        "psql -c 'select 1' mydb",
        "mysql -e 'show databases'",
        "top -b -n 1",
        "man -P cat tmux",
    ],
)
def test_forms_that_already_print_and_exit_run_as_written(monkeypatch, cmd):
    assert not master_ai._looks_interactive_run(cmd)
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm(cmd) == "ran"
    assert calls["run"] == [cmd]


@pytest.mark.parametrize(
    "cmd,hint",
    [
        ("vim notes.txt", "EDIT"),
        ("nano ~/.bashrc", "EDIT"),
        ("ssh host", "BatchMode"),
        ("sqlite3 ~/.hermes/state.db", "query"),
        ("python3 {tmp}/matrix_rain.py", "screen"),
    ],
)
def test_what_has_no_printing_form_is_refused_with_a_way_forward(
    monkeypatch, tmp_path, cmd, hint
):
    (tmp_path / "matrix_rain.py").write_text("print('rain')\n")
    cmd = cmd.format(tmp=tmp_path)
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm(cmd) is None
    assert calls["run"] == [] and calls["spawn"] == []
    assert calls["blocked"] and hint in calls["blocked"][0][2]


def test_an_approved_queue_entry_is_rerouted_the_same_way(monkeypatch):
    ran = []
    monkeypatch.setattr(master_ai, "run_command", lambda c: ran.append(c) or "ok")
    assert master_ai.run_in_terminal("tail -f ~/scripts/master.log") == "ok"
    assert ran == ["tail -n 50 ~/scripts/master.log"]
    assert "no-new-windows" in master_ai.run_in_terminal("vim notes.txt")
    assert ran == ["tail -n 50 ~/scripts/master.log"]


# The two other real refusals since 12-13: a | inside quoted search text was
# read as a pipe into the less or more pager ("learn|lessons", "\|more_hint").
@pytest.mark.parametrize(
    "cmd",
    [
        'wc -l /home/elijah/.master_ai_memory; rg -i "learn|lessons?" '
        "/home/elijah/.master_ai_memory | tail -30",
        'grep -n "_more_hint\\|MORE_HINT\\|more_hint" ninja/state_machine.py '
        '| head -20; grep -rn "more" ninja/*.css 2>/dev/null | head -10',
    ],
)
def test_a_bar_inside_quoted_search_text_is_not_a_pager(monkeypatch, cmd):
    assert not master_ai._looks_interactive_run(cmd)
    calls = _wire(monkeypatch)
    assert master_ai.confirm_runterm(cmd) == "ran"
    assert calls["run"] == [cmd] and calls["blocked"] == []


@pytest.mark.parametrize(
    "cmd", ["grep -ri foo ~/Mail | less", "ps aux|more", "journal | tail -f"]
)
def test_a_real_pipe_into_a_pager_is_still_seen(cmd):
    assert master_ai._looks_interactive_run(cmd)


# 2026-12-24 15:19 thread: Lijah said "find a way to do it without spawning a
# new terminal", and every refusal answered "This was a SAFETY block. Do NOT
# run another command that does the same thing in a different way ... stop."
# A no-window refusal is not a safety block: it carries the way forward.
def _feedback_for(cmd, record):
    from contextlib import ExitStack
    from unittest import mock

    from tests.test_master_ai_core import _patch_common

    with ExitStack() as st:
        _patch_common(st, MODE="auto")
        st.enter_context(
            mock.patch.object(master_ai, "confirm_run", lambda c, **k: None)
        )
        st.enter_context(
            mock.patch.object(master_ai, "confirm_runterm", lambda c, **k: None)
        )
        master_ai._LAST_BLOCKED_ACTION = record
        h = []
        master_ai.process_reply(f"RUN: {cmd}", h)
    return "\n".join(m["content"] for m in h if m["role"] == "user")


def test_a_no_window_refusal_points_the_way_instead_of_saying_stop():
    hint = "an editor waits for typing. To read the file use READ"
    text = _feedback_for(
        "vim notes.txt",
        {
            "command": "vim notes.txt",
            "reason": hint,
            "audit_kind": "RUNTERM-NO-WINDOWS",
        },
    )
    assert "[TOOL BLOCKED]" in text and hint in text
    assert "SAFETY block" not in text and "not a safety block" in text


def test_a_real_safety_block_still_says_stop():
    text = _feedback_for(
        "rm -rf ~/old",
        {
            "command": "rm -rf ~/old",
            "reason": "destructive delete",
            "audit_kind": "RUN-BLOCK",
        },
    )
    assert "This was a SAFETY block" in text
