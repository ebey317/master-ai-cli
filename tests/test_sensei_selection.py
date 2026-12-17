"""Mouse selection in the chat pane: what gets copied and what gets highlighted.

Oracle: what a person sees and expects to paste, worked out by hand from the
literal strings below (not produced by the code under test).
"""

from prompt_toolkit.formatted_text import ANSI, to_formatted_text

import sensei_selection as sel

LINES = ["hello world", "second line  ", "third"]


def test_single_line_drag_copies_exactly_the_dragged_cells():
    # columns 6..10 of "hello world" are "world"
    assert sel.selected_text(LINES, (0, 6), (0, 10)) == "world"


def test_drag_backwards_gives_the_same_text():
    assert sel.selected_text(LINES, (0, 10), (0, 6)) == "world"


def test_multi_line_drag_takes_the_tail_of_the_first_whole_middle_and_head_of_last():
    # from "world" through "thi" on line 3; middle line is whole, padding dropped
    assert sel.selected_text(LINES, (0, 6), (2, 2)) == "world\nsecond line\nthi"


def test_selection_past_the_end_of_a_line_is_clamped_not_an_error():
    assert sel.selected_text(LINES, (2, 0), (9, 99)) == "third"
    assert sel.selected_text([], (0, 0), (3, 3)) == ""


def test_wide_characters_use_display_columns_not_string_indexes():
    line = "📋 copy me"  # the emoji occupies display columns 0-1, space is col 2
    assert sel.selected_text([line], (0, 3), (0, 6)) == "copy"


def test_ansi_is_stripped_so_colours_never_reach_the_clipboard():
    colored = "\x1b[38;5;245m  📋  copied\x1b[0m"
    assert sel.strip_ansi(colored) == "  📋  copied"


def test_double_click_picks_the_word_under_the_pointer():
    assert sel.word_bounds("say hello there", 6) == (4, 8)
    assert sel.word_bounds("say hello there", 3) is None  # on the space


def _reversed_text(frags):
    return "".join(f[1] for f in frags if "reverse" in f[0])


def test_highlight_marks_exactly_the_selected_cells_and_keeps_all_text():
    frags = to_formatted_text(ANSI("hello world\nsecond line"))
    out = sel.highlight(frags, (0, 6), (1, 5))
    assert _reversed_text(out) == "world" + "\n" * 0 + "second"
    assert "".join(f[1] for f in out) == "hello world\nsecond line"


def test_highlight_keeps_existing_styles_underneath():
    frags = [("fg:ansired", "abcdef")]
    out = sel.highlight(frags, (0, 2), (0, 3))
    styles = {f[1]: f[0] for f in out}
    assert styles["cd"].startswith("fg:ansired") and "reverse" in styles["cd"]
    assert styles["ab"] == "fg:ansired"
