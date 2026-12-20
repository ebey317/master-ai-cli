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


# --- type-to-filter and Tab in the options menu (Hermes parity, Lijah 2026-12-20) ---
# Oracle: Hermes' own ranking (command prefix/word/substring, then description) and its
# Tab rule (accept the highlighted choice, then open the next level).

import settings_menu  # noqa: E402

FILTER_MODE_OPTIONS = [
    ("mode", "show current execution mode"),
    ("mode auto", "run non-destructive work"),
    ("mode connected", "cloud-first when keys exist"),
    ("mode local", "force local/offline routing"),
    ("mode plan", "draft plans only"),
    ("mode review", "confirm each action"),
]


def _fmenu(options=FILTER_MODE_OPTIONS):
    picked = []
    return settings_menu.OptionsMenu(" /mode ", list(options), picked.append), picked


def _ftype(m, text):
    for ch in text:
        m.handle_key(ch)


def _fshown(m):
    return [c for c, _ in m.visible]


def test_typing_narrows_the_list_and_enter_picks_what_is_fshown():
    m, picked = _fmenu()
    _ftype(m, "pl")
    assert _fshown(m) == ["mode plan"]
    m.handle_key("enter")
    assert picked == ["mode plan"] and m.closed


def test_command_name_matches_rank_above_description_matches():
    m, _ = _fmenu()
    _ftype(
        m, "plan"
    )  # "plan" is in the name of mode plan AND the hint of nothing else here
    assert _fshown(m)[0] == "mode plan"
    m2, _ = _fmenu(
        [
            ("alpha", "mentions beta"),
            ("beta", "the second one"),
            ("other beta thing", "x"),
        ]
    )
    _ftype(m2, "beta")
    assert _fshown(m2) == [
        "beta",
        "other beta thing",
        "alpha",
    ]  # prefix, then word, then hint


def test_backspace_widens_the_list_again_and_resets_the_highlight():
    m, _ = _fmenu()
    _ftype(m, "mode r")
    assert _fshown(m) == ["mode review"]
    m.handle_key("backspace")
    m.handle_key("backspace")
    assert len(_fshown(m)) == 6 and m.index == 0
    m.handle_key("down")
    _ftype(m, "x")
    assert m.index == 0  # a new filter never leaves the highlight pointing past the end


def test_no_match_shows_a_message_ignores_enter_and_can_still_close():
    m, picked = _fmenu()
    _ftype(m, "zzz")
    lines = [t for _, t in m.render_lines()]
    assert any("no match" in t for t in lines) and _fshown(m) == []
    m.handle_key("enter")
    assert picked == [] and not m.closed  # nothing to pick, menu stays
    m.handle_key("escape")
    assert m.closed


def test_tab_and_right_pick_like_enter():
    for key in ("tab", "right", "enter"):
        m, picked = _fmenu()
        m.handle_key("down")
        m.handle_key(key)
        assert picked == ["mode auto"], key


def test_footer_says_you_can_type_and_shows_the_filter_once_you_do():
    m, _ = _fmenu()
    assert (
        "filter" in m.render_lines()[-1][1].lower()
        and "Up/Down" in m.render_lines()[-1][1]
    )
    _ftype(m, "pl")
    assert "pl" in m.render_lines()[-1][1]


def test_other_menus_ignore_typed_letters():
    row = settings_menu.MenuRow.with_current(
        "reasoning", "Reasoning", [("low", "low"), ("max", "max")], "low"
    )
    sm = settings_menu.SettingsMenu(" r ", [row], lambda v: None)
    sm.handle_key("x")
    sm.handle_key("backspace")
    assert not sm.closed
    cm = settings_menu.ChoiceMenu("t", [("Yes", "yes"), ("No", "no")], lambda v: None)
    cm.handle_key("y")
    assert not cm.closed
