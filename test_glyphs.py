import glyphs as g


def test_every_icon_puts_its_text_in_the_same_column():
    icons = [g.NINJA, "●", "✓", "✗", "·", "⚡"]
    starts = set()
    for ic in icons:
        line = g.tag(ic, "hello")
        starts.add(g.cols(line[: line.index("hello")]))
    assert starts == {g.text_column()}


def test_wide_emoji_and_narrow_marks_both_fill_the_two_column_cell():
    assert g.cols(g.cell(g.NINJA)) == 2
    assert g.cols(g.cell("●")) == 2
    assert g.cols(g.cell("✓")) == 2


def test_variation_selectors_and_zero_width_joiners_take_no_columns():
    assert g.cols("✌️") == 1 and g.cols("a‍b") == 2


def test_indent_is_always_applied_and_text_is_optional():
    assert g.tag(g.NINJA, "x").startswith(g.INDENT + g.NINJA)
    assert g.tag(g.NINJA) == g.INDENT + g.NINJA
