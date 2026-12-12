"""Behavior tests for the structured chat format (turns.jsonl)."""

import json

import chat_format as cf

SCAFFOLD = (
    "[Current task list — 5/5 done, read fresh from disk, this is the real state]\n"
    "All tasks done.\n"
    "Continue from the tool output. If more inspection is needed, emit the next directive."
)


def _turn(turns, kind):
    return [t for t in turns if t["kind"] == kind]


def test_real_user_message_is_user_and_machine_resume_is_system():
    msgs = [
        {"role": "user", "content": "grade my harness"},
        {"role": "assistant", "content": "It is strong on local control."},
        {
            "role": "user",
            "content": "Continue automatically from the conversation summary above — resume",
        },
    ]
    turns = cf.turns_from_messages(msgs, "2026-12-12 03:04 PM")
    assert [t["kind"] for t in turns] == ["user", "assistant", "system_resume"]
    assert [t["role"] for t in turns] == ["user", "assistant", "system"]


def test_injected_scaffolding_is_stripped_from_tool_output_but_result_is_kept():
    body = "[RUN RESULT]\nCommand: ls\nExit: 0\nOutput:\nfile_a\n" + SCAFFOLD
    turns = cf.turns_from_messages([{"role": "user", "content": body}], "d")
    assert turns[0]["kind"] == "tool_result" and turns[0]["role"] == "tool"
    assert "file_a" in turns[0]["text"]
    assert "Current task list" not in turns[0]["text"]
    assert "Continue from the tool output" not in turns[0]["text"]


def test_user_text_that_mentions_a_task_list_is_not_cut():
    said = "please show the [Current task list] banner you keep adding"
    turns = cf.turns_from_messages([{"role": "user", "content": said}], "d")
    assert turns[0]["text"] == said and turns[0]["kind"] == "user"


def test_long_tool_output_is_collapsed_with_its_real_length_recorded():
    big = "[RUN RESULT]\nOutput:\n" + ("x" * 9000)
    t = cf.turns_from_messages([{"role": "user", "content": big}], "d")[0]
    assert t["truncated"] is True and t["chars"] == len(big)
    assert len(t["text"]) <= cf.TOOL_TEXT_LIMIT + 200


def test_failed_blocked_and_repair_blocks_get_their_own_kind():
    kinds = {
        "[TOOL FAILED]\nRUN command ran but failed": "tool_failed",
        "[TOOL BLOCKED]\nsafeguard": "tool_blocked",
        "[Directive repair]\nYou said you'd do that": "system_repair",
        "[File contents]\n--- a.py ---\nprint(1)": "tool_result",
    }
    for text, want in kinds.items():
        got = cf.turns_from_messages([{"role": "user", "content": text}], "d")[0]
        assert got["kind"] == want, text


def test_legacy_chat_text_round_trips_to_the_same_kinds_as_live_messages():
    text = (
        "[2026-12-12 03:04 PM] You: grade my harness\n"
        "[2026-12-12 03:04 PM] AI: It is strong.\n"
        "\n[2026-12-12 03:04 PM] ── RUN ──\n"
        "[RUN RESULT]\nCommand: ls\nExit: 0\nOutput:\nfile_a\n" + SCAFFOLD + "\n"
        "[2026-12-12 03:05 PM] ── FAILED ──\n[TOOL FAILED]\nboom\n"
        "[2026-12-12 03:05 PM] You: Continue automatically from the conversation summary above\n"
    )
    turns = cf.turns_from_chat_text(text)
    assert [t["kind"] for t in turns] == [
        "user",
        "assistant",
        "tool_result",
        "tool_failed",
        "system_resume",
    ]
    assert turns[0]["ts"] == "2026-12-12 03:04 PM" and turns[0]["n"] == 1
    assert "Current task list" not in turns[2]["text"]


def test_write_then_read_turns_file_is_one_json_object_per_line(tmp_path):
    turns = cf.turns_from_messages(
        [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}],
        "2026-12-12 03:04 PM",
    )
    p = tmp_path / "1.turns.jsonl"
    cf.write_turns(p, turns)
    lines = p.read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["text"] == "hi"
    assert cf.read_turns(p) == turns
    assert cf.turns_path_for(tmp_path / "1.chat") == p


def test_conversation_view_hides_machinery():
    turns = cf.turns_from_messages(
        [
            {"role": "user", "content": "grade my harness"},
            {"role": "user", "content": "[RUN RESULT]\nOutput:\nnoise"},
            {"role": "assistant", "content": "It is strong."},
        ],
        "d",
    )
    assert [t["text"] for t in cf.conversation(turns)] == [
        "grade my harness",
        "It is strong.",
    ]
