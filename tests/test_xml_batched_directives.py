"""MiMo batches directives as one XML call; each must become its own directive line."""

import dispatch


def test_batched_directives_call_becomes_one_directive_per_line():
    reply = (
        "Pulling the listing.<tool_call><function=server-dispatch>"
        '<parameter=directives>["RUN python3 /tmp/rundown.py > /tmp/out.txt 2>&1; wc -l /tmp/out.txt", '
        '"READ /tmp/out.txt"]</parameter></function></tool_call>'
    )
    out = dispatch._xml_tool_calls_to_directives(reply)
    # the outer <tool_call> tags are stripped later by the caller's tag pass
    lines = [
        ln.replace("<tool_call>", "").replace("</tool_call>", "").strip()
        for ln in out.splitlines()
    ]
    assert any(
        ln.endswith(
            "RUN: python3 /tmp/rundown.py > /tmp/out.txt 2>&1; wc -l /tmp/out.txt"
        )
        for ln in lines
    )
    assert "READ: /tmp/out.txt" in lines
    assert "<function" not in out


def test_non_json_directives_value_is_left_to_the_old_path():
    out = dispatch._xml_tool_calls_to_directives(
        "<function=run><parameter=command>echo hi</parameter></function>"
    )
    assert "RUN: echo hi" in out
