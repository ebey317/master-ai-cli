import re

import glyphs as g

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def start_of(line, word):
    plain = _ANSI.sub("", line)
    return g.cols(plain[: plain.index(word)])


def test_only_the_ninja_and_the_gi_sit_in_the_logo_column():
    for logo in g.LOGOS:
        assert start_of(g.tag(logo, "hello"), "hello") == g.text_column()
        assert g.tag(logo, "x").startswith(g.INDENT + logo)


def test_every_other_icon_is_one_step_in_and_they_all_line_up():
    icons = ["●", "📄", "🔒", "✅", "❌", "⚠", "⚡", "→", "·", "✓"]
    starts = {start_of(g.tag(ic, "hello"), "hello") for ic in icons}
    assert starts == {g.step_text_column()}
    icon_cols = {g.cols(_ANSI.sub("", g.tag(ic, "x")).split(ic)[0]) for ic in icons}
    assert icon_cols == {g.text_column()}  # the icons sit where logo text starts


def test_wide_emoji_and_narrow_marks_both_fill_the_two_column_cell():
    assert g.cols(g.cell("🥷")) == 2 and g.cols(g.cell("●")) == 2


def test_variation_selectors_and_zero_width_joiners_take_no_columns():
    assert g.cols("✌\ufe0f") == 1 and g.cols("a\u200db") == 2


def test_colour_paints_the_icon_without_moving_the_text_column():
    assert start_of(g.tag("●", "RAN", colour="\x1b[32m"), "RAN") == g.step_text_column()


def test_labels_pad_to_one_width_so_details_line_up():
    a = g.tag("●", g.label("RAN") + "x")
    b = g.tag("📄", g.label("Read") + "x")
    assert (
        start_of(a, "x") == start_of(b, "x") == g.step_text_column() + g.LABEL_WIDTH + 1
    )


def test_the_longest_label_still_has_a_space_before_its_details():
    assert g.label("auto-flow").endswith(" ")


def test_a_long_line_wraps_with_every_extra_line_under_the_first_lines_text():
    text = "Cloud send wants to include private content " * 4
    out = _ANSI.sub("", g.tag("🔒", text, width=60)).split("\n")
    assert len(out) > 1
    first = start_of(out[0], "Cloud")
    assert all(len(l) - len(l.lstrip(" ")) == first for l in out[1:])
    assert all(len(l) <= 60 for l in out)


def test_explicit_newlines_also_hang_under_the_text_and_colour_does_not_count():
    out = _ANSI.sub(
        "", g.tag("●", "\x1b[31mERROR\x1b[0m first\nsecond", width=80)
    ).split("\n")
    assert out[1].startswith(" " * g.step_text_column() + "second")


def test_logo_lines_hang_under_their_own_text_too():
    out = g.tag("🥷", "word " * 40, width=50).split("\n")
    assert all(l.startswith(" " * g.text_column()) for l in out[1:])
