"""Tool steps in the CLI thread (2026-12-19, Lijah: the "[thinking: SEARCH]"
lines were generic and ugly, and SEARCH lines were printed as if they were
Sensei's answer). Drives the real master_ai.process_reply with a fake web
search and checks what lands on screen and what is drawn as the reply."""

import re

import pytest

import dispatch
import master_ai

ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture()
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    drawn = []
    monkeypatch.setattr(
        master_ai, "web_search", lambda q: f"[Search]\n1. one for {q}\n2. two\n3. three"
    )
    monkeypatch.setattr(
        master_ai,
        "render_reply",
        lambda text, prefix=None, suffix=None: drawn.append(text),
    )

    def go(reply):
        history = [{"role": "system", "content": "s"}]
        master_ai.process_reply(reply, history, continue_after_tools=True)
        return ANSI.sub("", capsys.readouterr().out), drawn, history

    return go


def test_search_shows_one_clean_step_with_its_result(run):
    out, _, _ = run("SEARCH: best self-improving agent harness")
    assert "[thinking: SEARCH" not in out
    step = next(ln for ln in out.splitlines() if "🌐" in ln)
    assert "search" in step and "best self-improving agent harness" in step
    assert "1. one for best self-improving agent harness" in out  # titles on rails
    assert "3 results" in out.splitlines()[-1] or "3 results" in out


def test_tool_lines_are_never_drawn_as_the_answer(run):
    _, drawn, history = run(
        "Let me look that up.\nSEARCH: best agent harness\nSEARCH: reddit agent harness"
    )
    assert drawn == ["Let me look that up."]
    # the searches still ran and went back to the model
    fed = " ".join(m["content"] for m in history)
    assert "best agent harness" in fed and "reddit agent harness" in fed


def test_prose_that_mentions_a_search_still_shows(run):
    _, drawn, _ = run("I did a quick search: nothing new came up.")
    assert drawn == ["I did a quick search: nothing new came up."]


def test_a_run_prints_its_command_once(run, monkeypatch):
    """2026-12-19 (Lijah, on screen): every command showed twice, as
    "⚡ auto-flow <cmd>" and then the "⚡ run <cmd>" card."""
    monkeypatch.setitem(master_ai.__dict__, "MODE", "auto")
    out, _, _ = run("RUN: echo onecard_marker_7")
    shown = [ln for ln in out.splitlines() if "echo onecard_marker_7" in ln]
    assert len(shown) == 1, out
    assert "⚡" in shown[0] and "run" in shown[0]
    after = out.split(shown[0], 1)[1].lstrip("\n").splitlines()
    assert after and after[0].lstrip().startswith(("├─", "└─"))  # the card follows


LIJAH_STOPPED_TURN = (
    "Counting skill directories that actually contain a SKILL.md, since one "
    "entry in that listing is a log file rather than a skill. That log file "
    "isn't a skill, so I'm verifying the true count before giving you a number."
)


def test_a_promise_to_check_is_sent_back_to_be_done(run):
    """2026-12-19 (Lijah's screen): this reply ended the turn with no number
    and nothing run. It is a promise, so Sensei is told to do the work."""
    out, drawn, history = run(LIJAH_STOPPED_TURN)
    assert drawn == []  # not shown as a finished answer
    assert "[Directive repair]" in history[-1]["content"]
    assert "forcing a retry" in out


@pytest.mark.parametrize(
    "answer",
    [
        "You have 13 skills in your library.",
        "I'm seeing 13 entries, and one of them is a log file, so the real count is 12.",
        "I'm not sure which profile you mean: default or leaktest?",
    ],
)
def test_real_answers_are_not_mistaken_for_promises(run, answer):
    _, drawn, history = run(answer)
    assert drawn == [answer]
    assert "[Directive repair]" not in history[-1]["content"]


# --- A reply made only of MCP calls must go on to read the result (2026-12-20) ---
# Live failure: Sensei fetched two skill pages with MCP_CALL, the results went into
# history, and the turn then ended as if the model had given its final answer. Nothing
# ever read the pages; the next message had to restart the work. RUN/SEARCH/READ already
# continue; MCP_CALL did not.
# Oracle: the contract every other tool step here already keeps -- after a tool ran
# with continue_after_tools, process_reply returns None (= "call the model again") and
# the last history message tells the model to continue from the output.


@pytest.fixture()
def mcp_run(tmp_path, monkeypatch, capsys):
    import sys
    import types

    monkeypatch.chdir(tmp_path)
    calls = []
    fake = types.ModuleType("sensei_mcp_client")

    def call_tool(server, tool, args):
        calls.append((server, tool))
        if args.get("url") == "https://down.test":
            return {"ok": False, "error": "server down"}
        return {"ok": True, "result": {"page": "the page text"}}

    fake.call_tool = call_tool
    monkeypatch.setitem(sys.modules, "sensei_mcp_client", fake)
    monkeypatch.setattr(master_ai, "render_reply", lambda *a, **k: None)
    monkeypatch.setattr(
        master_ai, "_validation_gate", lambda gate_input, *a, **k: (gate_input, [])
    )

    def go(reply, continue_after_tools=True):
        history = [{"role": "system", "content": "s"}]
        out = master_ai.process_reply(
            reply, history, continue_after_tools=continue_after_tools
        )
        capsys.readouterr()
        return out, history, calls

    return go


def test_mcp_only_reply_asks_the_model_to_continue_from_the_result(mcp_run):
    out, history, calls = mcp_run(
        'MCP_CALL: websearch scrape_page {"url": "https://a.test"}'
    )
    assert calls == [("websearch", "scrape_page")]
    assert out is None  # None = go back to the model, not "final answer"
    assert any("the page text" in m["content"] for m in history)
    assert "Continue from the tool output" in history[-1]["content"]


def test_a_failed_mcp_call_also_continues_so_the_model_can_react(mcp_run):
    out, history, calls = mcp_run(
        'MCP_CALL: websearch scrape_page {"url": "https://down.test"}'
    )
    assert calls == [("websearch", "scrape_page")]
    assert out is None
    assert "Continue from the tool output" in history[-1]["content"]


def test_mcp_does_not_force_a_continuation_when_the_caller_did_not_ask_for_one(mcp_run):
    out, history, _ = mcp_run(
        'MCP_CALL: websearch scrape_page {"url": "https://a.test"}',
        continue_after_tools=False,
    )
    assert not any("Continue from the tool output" in m["content"] for m in history)


# --- DeepSeek DSML single-bar markup must become real directives (2026-12-20) ---
# Live failure: DeepSeek V4.1 prints <｜DSML｜tool_calls> blocks with a SINGLE
# fullwidth bar on each side of DSML, optionally with a space after each
# marker. Only the older doubled-bar form was stripped, so these printed as
# raw text and nothing ran.


def _directive_lines(out):
    return [line.strip() for line in out.splitlines() if line.strip()]


def test_bare_run_tag_block_becomes_a_run_directive():
    # The exact reply DeepSeek V4.1 gave in Lijah's chat 2026-12-25 07:29; it ran
    # nothing and the chat showed a bare 🥋.
    reply = "<RUN>\ngrep -lE '^18[.):] ' /home/elijah/.master_ai_profiles/default/chats/*.chat | head -20\n</RUN>"
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == [
        "RUN: grep -lE '^18[.):] ' /home/elijah/.master_ai_profiles/default/chats/*.chat | head -20"
    ]


def test_bare_tag_block_with_two_commands_runs_both_and_joins_a_continued_line():
    reply = "Checking.\n<run>\ndf -h \\\n  /home\nfree -h\n</run>\nDone."
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == [
        "Checking.",
        "RUN: df -h /home",
        "RUN: free -h",
        "Done.",
    ]


def test_bare_read_tag_on_one_line_becomes_a_read_directive():
    out = dispatch._xml_tool_calls_to_directives("<READ>/etc/hostname</READ>")
    assert _directive_lines(out) == ["READ: /etc/hostname"]


def test_a_run_tag_quoted_inside_a_sentence_is_left_alone():
    reply = "Some models write <RUN>ls</RUN> instead of the plain form."
    assert dispatch._xml_tool_calls_to_directives(reply) == reply


def test_single_bar_dsml_tool_call_becomes_run_directive():
    reply = (
        '<｜DSML｜tool_calls><｜DSML｜invoke name="RUN">'
        '<｜DSML｜parameter name="command" string="true">ls -1 /home/elijah/packs'
        "</｜DSML｜parameter></｜DSML｜invoke></｜DSML｜tool_calls>"
    )
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == ["RUN: ls -1 /home/elijah/packs"]


def test_single_bar_dsml_with_spaces_after_markers_becomes_run_directive():
    reply = (
        '<｜DSML｜ calls> <｜DSML｜ invoke name="RUN"> '
        '<｜DSML｜ parameter name="command" string="true">ls -1 /home/elijah/packs'
        "</｜DSML｜ parameter> </｜DSML｜ invoke> </｜DSML｜ calls>"
    )
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == ["RUN: ls -1 /home/elijah/packs"]


def test_single_bar_dsml_multiple_invokes_become_one_line_each():
    reply = (
        "<｜DSML｜tool_calls>"
        '<｜DSML｜invoke name="RUN">'
        '<｜DSML｜parameter name="command" string="true">echo one'
        "</｜DSML｜parameter></｜DSML｜invoke>"
        '<｜DSML｜invoke name="RUN">'
        '<｜DSML｜parameter name="command" string="true">echo two'
        "</｜DSML｜parameter></｜DSML｜invoke>"
        "</｜DSML｜tool_calls>"
    )
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == ["RUN: echo one", "RUN: echo two"]


def test_doubled_bar_dsml_still_becomes_run_directive():
    reply = (
        '<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="RUN">'
        '<｜｜DSML｜｜parameter name="command" string="true">ls -1 /home/elijah/packs'
        "</｜｜DSML｜｜parameter></｜｜DSML｜｜invoke></｜｜DSML｜｜tool_calls>"
    )
    out = dispatch._xml_tool_calls_to_directives(reply)
    assert _directive_lines(out) == ["RUN: ls -1 /home/elijah/packs"]


def test_plain_prose_mentioning_dsml_is_untouched():
    reply = "DeepSeek DSML markers are just text in this sentence."
    assert dispatch._xml_tool_calls_to_directives(reply) == reply


def test_bare_dsml_marker_in_prose_is_byte_identical():
    reply = "Talking about <｜DSML｜ in prose is fine."
    assert dispatch._xml_tool_calls_to_directives(reply) == reply


def test_single_bar_dsml_with_spaces_is_exactly_one_clean_line():
    reply = (
        '<｜DSML｜ calls> <｜DSML｜ invoke name="RUN"> '
        '<｜DSML｜ parameter name="command" string="true">ls -1 /home/elijah/packs'
        "</｜DSML｜ parameter> </｜DSML｜ invoke> </｜DSML｜ calls>"
    )
    assert (
        dispatch._xml_tool_calls_to_directives(reply) == "RUN: ls -1 /home/elijah/packs"
    )


# --- A BROKEN DeepSeek call (no command inside) is sent back, not dropped ---
# Live 2026-12-20: after `--help` showed the right syntax, DeepSeek V4.1
# replied with ONLY this (copied from the saved chat). No directive came out
# of it, the screen showed an empty answer and the task stopped mid-way.

EMPTY_DSML = (
    "<｜DSML｜ calls>\n"
    '<｜DSML｜ invoke name="RUN"/>\n'
    "</｜DSML｜ parameter>\n"
    "</｜DSML｜ invoke>\n"
    "</｜DSML｜ calls>"
)


def test_empty_dsml_tool_call_goes_back_for_repair_not_to_the_screen(run):
    _, drawn, history = run(EMPTY_DSML)
    assert drawn == []  # nothing shown as if it were an answer
    assert history[-1]["role"] == "user"
    assert history[-1]["content"].startswith("[Directive repair]")
    assert "came through empty" in history[-1]["content"]


def test_prose_about_parameters_is_not_mistaken_for_a_tool_call(run):
    _, drawn, history = run("The function takes one parameter and returns a list.")
    assert drawn == ["The function takes one parameter and returns a list."]
    assert not any(
        str(m.get("content", "")).startswith("[Directive repair]") for m in history
    )
