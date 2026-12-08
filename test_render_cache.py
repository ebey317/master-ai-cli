"""The chat is only re-laid-out when it actually changes."""

from prompt_toolkit.application import current
from prompt_toolkit.application.dummy import DummyApplication
from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI

from sensei_tui import SafeFormattedTextControl


def test_reuses_layout_until_text_width_or_cursor_changes():
    state = {"text": ANSI("one\ntwo"), "y": 1}
    control = SafeFormattedTextControl(
        text=lambda: state["text"], get_cursor_position=lambda: Point(0, state["y"])
    )
    app = DummyApplication()

    def frame(width=80):
        app.render_counter += 1  # what a real render does
        control.reset()
        return control.create_content(width, 10)

    with current.set_app(app):
        first = frame()
        assert frame() is first
        assert frame(40) is not first
        state["y"] = 0
        assert frame().cursor_position.y == 0
        state["text"] = ANSI("one\ntwo\nthree")
        assert frame().line_count == 3
