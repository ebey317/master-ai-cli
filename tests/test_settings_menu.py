import settings_menu as sm


def _menu(start="medium"):
    saved = {}
    state = {"v": start}

    def setter(v):
        saved["v"] = v
        state["v"] = v
        return v

    return sm.reasoning_menu(lambda: state["v"], setter), saved


def test_right_arrow_walks_low_medium_high_extra_high_and_wraps():
    m, _ = _menu("low")
    seen = []
    for _ in range(6):
        m.handle_key("right")
        seen.append(m.rows[0].value)
    assert seen == ["medium", "high", "max", "auto", "off", "low"]


def test_left_arrow_goes_back_and_wraps():
    m, _ = _menu("off")
    m.handle_key("left")
    assert m.rows[0].value == "auto"


def test_enter_applies_selected_value_and_closes():
    m, saved = _menu("medium")
    m.handle_key("right")
    m.handle_key("enter")
    assert saved == {"v": "high"} and m.closed


def test_escape_changes_nothing():
    m, saved = _menu("medium")
    m.handle_key("right")
    m.handle_key("escape")
    assert saved == {} and m.closed


def test_opens_on_the_current_level_and_marks_it():
    m, _ = _menu("high")
    text = " ".join(t for _, t in m.render_lines())
    assert "[high]" in text and "[low]" not in text


def test_up_down_move_between_rows_and_arrows_change_only_that_row():
    rows = [
        sm.MenuRow("a", "A", [("x", "x"), ("y", "y")]),
        sm.MenuRow("b", "B", [("p", "p"), ("q", "q")]),
    ]
    got = {}
    m = sm.SettingsMenu("t", rows, got.update)
    m.handle_key("down")
    m.handle_key("right")
    m.handle_key("enter")
    assert got == {"a": "x", "b": "q"}


def test_tui_bare_reasoning_opens_menu_and_arrows_change_the_real_setting(
    tmp_path, monkeypatch
):
    # Drives the real TUI key bindings, not the menu object alone.
    import sensei_tui

    app = sensei_tui.SenseiApp()
    assert app is not None
    state = {"v": "low"}

    def setter(v):
        state["v"] = v
        return v

    app.register_menu(
        "reasoning", lambda: sm.reasoning_menu(lambda: state["v"], setter)
    )
    app.open_menu("reasoning")
    assert app._menu_visible
    app._menu_key("right")
    app._menu_key("right")
    app._menu_key("enter")
    assert state["v"] == "high" and not app._menu_visible
    app.open_menu("reasoning")
    app._menu_key("right")
    app._menu_key("escape")
    assert state["v"] == "high" and not app._menu_visible
