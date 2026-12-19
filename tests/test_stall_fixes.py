"""Three real stall causes seen in the Sensei agent's thread (2026-12-18)."""

import pytest

import directive_xml_noise as dxn
import master_ai


@pytest.mark.parametrize(
    "raw,expected",
    [
        (
            "node --check a.js && echo OK<parameter=name>bash",
            "node --check a.js && echo OK",
        ),
        ("cat ~/MD/PROGRESS.md<parameter=name>bash", "cat ~/MD/PROGRESS.md"),
        ("<parameter=command>ls -la</parameter>", "ls -la"),
        ("ls</parameter>", "ls"),
        ('echo "a < b"', 'echo "a < b"'),
    ],
)
def test_qwen_style_parameter_tags_are_not_part_of_the_command(raw, expected):
    assert dxn.strip_arg_xml_noise(raw) == expected


def test_run_directive_with_parameter_tag_actually_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    history = [{"role": "system", "content": "s"}]
    master_ai.process_reply("RUN: echo stallfix_marker<parameter=name>bash", history)
    seen = capsys.readouterr().out + " ".join(m["content"] for m in history)
    assert "stallfix_marker" in seen


@pytest.mark.parametrize(
    "cmd",
    [
        "cat a.txt | grep zzz | head -5",
        "grep -rn nothing .",
        "diff a b",
        "test -f /nope",
    ],
)
def test_exit_1_from_search_or_compare_is_an_answer_not_a_failure(cmd):
    assert master_ai._is_informational_cmd(cmd, 1) is True


@pytest.mark.parametrize("cmd", ["pytest -q", "python3 build.py", "git push"])
def test_exit_1_from_a_real_program_is_still_a_failure(cmd):
    assert master_ai._is_informational_cmd(cmd, 1) is False


def test_stall_notice_waits_longer_than_a_slow_model_needs_to_think():
    import sensei_tables

    assert sensei_tables._STALL_TIMEOUT_S >= 240
