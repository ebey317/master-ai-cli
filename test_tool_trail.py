"""Hermes-style tool-call rendering: header, collapsed output on rails, result line."""

import tool_trail as tt


def plain(s):
    return tt.visible(s)


def test_header_has_marker_verb_and_target():
    h = plain(tt.start("run", "git status"))
    assert "⚡" in h and "run" in h and "git status" in h


def test_each_tool_has_its_own_icon_and_unknown_tools_keep_the_dot():
    # 2026-12-19 (Lijah): one generic marker for every tool looked like a template
    assert "🌐" in plain(tt.start("search", "agent harness"))
    assert "📜" in plain(tt.start("read", "plan.md"))
    assert "●" in plain(tt.start("weird", "x"))
    # every icon draws two columns wide, so the names line up
    import glyphs

    assert all(glyphs.cols(i) == 2 for i in tt.ICONS.values())


def test_search_titles_and_a_result_line_without_a_line_count():
    titles = tt.search_titles("[Search]\n1. One\n   https://a\n2. Two\n3. Three")
    assert titles == ["1. One", "2. Two", "3. Three"]
    block = plain(
        tt.finish(
            "search",
            "\n".join(titles),
            ok=True,
            exit_code=None,
            seconds=0.5,
            note="3 results",
            count_lines=False,
        )
    )
    assert "1. One" in block and "3 results" in block.splitlines()[-1]
    assert "lines" not in block.splitlines()[-1]


def test_success_block_shows_few_lines_then_a_check_result_with_timing():
    out = "\n".join(f"line{i}" for i in range(1, 13))
    block = plain(tt.finish("run", out, ok=True, exit_code=0, seconds=0.42))
    lines = block.splitlines()
    assert any("line1" in l for l in lines) and not any("line12" in l for l in lines)
    assert any("… +" in l and "more line" in l for l in lines)  # collapsed count
    assert lines[-1].lstrip().startswith("└─") and "✓" in lines[-1]
    assert "0.4s" in lines[-1] and "12 lines" in lines[-1]
    assert all(l.lstrip().startswith("├─") for l in lines[:-1])


def test_failure_shows_more_output_and_a_cross_with_exit_code():
    out = "\n".join(f"err{i}" for i in range(1, 13))
    block = plain(tt.finish("run", out, ok=False, exit_code=2, seconds=1.0))
    assert "err8" in block and "✗" in block.splitlines()[-1]
    assert "exit 2" in block.splitlines()[-1]


def test_empty_output_is_just_the_result_line():
    block = plain(tt.finish("run", "", ok=True, exit_code=0, seconds=0.01))
    assert len(block.splitlines()) == 1 and "✓" in block


def test_long_lines_are_cut_to_the_terminal_width():
    block = plain(
        tt.finish("run", "x" * 500, ok=True, exit_code=0, seconds=0.1, width=60)
    )
    assert all(len(l) <= 60 for l in block.splitlines())


def test_timeout_and_error_results_have_their_own_wording():
    t = plain(
        tt.finish(
            "run", "", ok=False, exit_code=124, seconds=300, note="timeout (5 min)"
        )
    )
    assert "timeout (5 min)" in t and "✗" in t


def test_duration_formats_seconds_and_minutes():
    assert tt.fmt_seconds(0.04) == "0.0s" and tt.fmt_seconds(75) == "1m 15s"


def test_header_can_colour_the_command_after_fitting_it():
    h = tt.start(
        "run", "ls -la /path " + "x" * 300, width=50, colorize=lambda s: f"<<{s}>>"
    )
    p = plain(h)
    assert "<<ls -la" in p and p.rstrip().endswith(">>")
    assert len(p.splitlines()[-1]) <= 54


def test_long_output_folds_short_by_default_and_full_with_ctrl_o(monkeypatch):
    monkeypatch.setattr(tt, "FOLDS", True)
    out = "\n".join(f"line {i}" for i in range(1, 21))
    block = tt.finish("run", out, ok=True, exit_code=0, seconds=0.1, width=80)
    short = tt.visible(tt.apply_folds(block, expanded=False))
    full = tt.visible(tt.apply_folds(block, expanded=True))
    # oracle: 20 lines of output, SUCCESS_LINES (4) shown collapsed, all 20 expanded
    assert "line 4" in short and "line 5" not in short and "ctrl+o to show" in short
    assert "line 20" in full and "ctrl+o to hide" in full
    assert "" not in short + full and "" not in full
    assert (
        short.rstrip().splitlines()[-1] == full.rstrip().splitlines()[-1]
    )  # same result line


def test_short_output_and_plain_terminals_never_get_markers(monkeypatch):
    monkeypatch.setattr(tt, "FOLDS", True)
    assert "" not in tt.finish("run", "one\ntwo", ok=True, exit_code=0, seconds=0.1)
    monkeypatch.setattr(tt, "FOLDS", False)
    many = "\n".join(str(i) for i in range(30))
    assert "" not in tt.finish("run", many, ok=True, exit_code=0, seconds=0.1)


def test_a_fold_cut_in_half_by_the_buffer_trim_leaves_no_marker_lines():
    text = "kept line\n\nfull body\n\nafter"
    assert "" not in tt.apply_folds(text, expanded=False)
