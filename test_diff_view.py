"""Edit diffs: only changed lines are marked, with real line numbers."""

import re

import diff_view as dv
import glyphs

ANSI = re.compile(r"\x1b\[[0-9;]*m")
OLD = "a\nb\nc\nd\ne\nf\n"


def test_a_one_line_change_marks_one_removed_and_one_added_line():
    # oracle: changing line 3 of six lines is 1 removal + 1 addition, not 6+6
    rows = dv.rows(OLD, OLD.replace("c\n", "C\n"))
    assert [(k, n, t) for k, n, t in rows if k != " "] == [("-", 3, "c"), ("+", 3, "C")]
    assert dv.counts(OLD, OLD.replace("c\n", "C\n")) == (1, 1)


def test_context_is_kept_around_the_change_but_far_lines_are_not():
    rows = dv.rows(OLD, OLD.replace("c\n", "C\n"))
    context = [t for k, _n, t in rows if k == " "]
    assert context == ["b", "d"]  # CONTEXT = 1 line each side


def test_two_distant_changes_are_split_by_a_gap_marker():
    old = "".join(f"line{i}\n" for i in range(1, 21))
    new = old.replace("line2\n", "two\n").replace("line18\n", "eighteen\n")
    kinds = [k for k, _n, _t in dv.rows(old, new)]
    assert "…" in kinds


def test_render_fits_the_panel_and_reports_the_tally_and_first_line():
    old = "x = 1\n" * 3 + "y = 'a very long line ' * 40\n"
    new = old.replace("y = 'a very", "y = 'an extremely")
    out = ANSI.sub("", dv.render("/tmp/demo.py", old, new, width=60)).split("\n")
    assert all(glyphs.cols(line) <= 60 for line in out)
    assert "demo.py" in out[0] and "+1 −1" in out[0]
    assert out[-1].strip().startswith("└─ +1 −1 · line 4")


def test_long_diffs_are_clipped_with_a_count():
    new = "".join(f"n{i}\n" for i in range(80))
    out = ANSI.sub("", dv.render("f.txt", "", new, width=70))
    assert "more lines" in out.split("\n")[-1]
