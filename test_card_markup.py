from gi.repository import Pango

from ninja.card_markup import card_markup
from ninja.state_machine import ThootieState, _friendly_state

CARD = 'WHO: Tahuti agent\nWHAT: Run a command\nHOW: ls -la ~/p | grep "a&b" > <out>\nplain line'


def visible(markup):
    ok, _attrs, text, _acc = Pango.parse_markup(markup, -1, "\0")
    assert ok
    return text


def test_styling_never_changes_the_words_being_approved():
    assert visible(card_markup(CARD, "#888888", "#ffffff")) == CARD


def test_special_characters_in_a_command_are_escaped_not_interpreted():
    m = card_markup('HOW: echo "<b>x</b>" && true', "#888888", "#ffffff")
    assert "<b>x</b>" not in m and visible(m) == 'HOW: echo "<b>x</b>" && true'


def test_command_rows_are_coloured_by_role_and_other_rows_are_not():
    m = card_markup(CARD, "#888888", "#ffffff")
    how = [l for l in m.split("\n") if "HOW" in l][0]
    assert 'foreground="#87d787"' in how  # program
    assert 'foreground="#d7af5f"' in how  # flag
    who = [l for l in m.split("\n") if "WHO" in l][0]
    assert "#87d787" not in who


def test_status_line_uses_plain_words_not_internal_state_names():
    assert _friendly_state(ThootieState.APPROVAL_PRESENTED) == "NEEDS YOUR OK"
    assert _friendly_state(ThootieState.IDLE) == "READY"
    assert "-" not in _friendly_state(ThootieState.APPROVED_RUN)


def test_card_height_fits_the_text_but_never_passes_the_maximum():
    from ninja.state_machine import ThootieOverlay as O

    assert O.card_height_for(O, 10) == O.MIN_CARD_HEIGHT  # tiny text: not tiny card
    mid = O.card_height_for(O, 120)
    assert O.MIN_CARD_HEIGHT < mid < O.MAX_CARD_HEIGHT
    assert O.card_height_for(O, 5000) == O.MAX_CARD_HEIGHT  # long text scrolls
