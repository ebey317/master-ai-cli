import re

import plan_letter

PLAN = (
    "1. Delete the old backup folder.\n"
    "2. Upload the report to https://example.com.\n"
    "3. Restart the service."
)


def test_letter_has_required_parts_and_no_secrets():
    letter, steps, ok = plan_letter.build_letter(
        PLAN, "clean up my backups and send the report"
    )
    assert ok is True
    for phrase in (
        "Dear Lijah",
        "WHAT I'LL DO",
        "WHERE",
        "WHY this way",
        "HOW LONG and WHAT IT COSTS",
        "WHAT COULD GO WRONG",
        "WHO",
        "Want me to go ahead, change something, or stop?",
    ):
        assert phrase in letter
    assert "```" not in letter
    assert not re.search(r"sk-[A-Za-z0-9]{8,}|tp-[A-Za-z0-9]{8,}", letter)
    for step in steps:
        assert step[:20] in letter


def test_letter_redacts_key_like_text():
    plan = "1. Use the key sk-ABCDEFGHIJKLMNOP to connect.\n2. Delete the file."
    letter, steps, ok = plan_letter.build_letter(plan, "connect and clean up")
    assert ok is True
    assert "sk-ABCDEFGHIJKLMNOP" not in letter
    assert "sk-" not in letter


def test_fallback_when_a_step_is_missing(monkeypatch):
    def bad_body(steps, request):
        return (
            "Dear Lijah,\n\nYou asked me to: "
            + request
            + "\n\nWHAT I'LL DO\n1. only the first step\n"
        )

    monkeypatch.setattr(plan_letter, "_body", bad_body)
    letter, steps, ok = plan_letter.build_letter(PLAN, "do the cleanup")
    assert ok is False
    assert len(steps) == 3
    for step in steps:
        assert step[:20] in letter
    assert "```" not in letter


def test_fallback_letter_is_complete_and_plain():
    letter = plan_letter._fallback_letter(
        ["Delete the old backup folder.", "Upload the report to https://example.com."],
        "clean up and send",
    )
    for phrase in ("WHAT I'LL DO", "WHERE", "WHY this way", "WHO"):
        assert phrase in letter
    assert "Delete the old backup folder." in letter
    assert "https://example.com" in letter


def test_menu_right_right_enter_goes_ahead():
    got = []
    m = plan_letter.choice_menu(got.append)
    m.handle_key("right")
    m.handle_key("right")
    m.handle_key("enter")
    assert got == ["go"]
    assert m.closed


def test_menu_escape_stops():
    got = []
    m = plan_letter.choice_menu(got.append)
    m.handle_key("escape")
    assert got == ["stop"]
    assert m.closed


def test_tui_choice_menu_drives_the_real_tui_keys():
    import sensei_tui

    app = sensei_tui.SenseiApp()
    assert app is not None
    got = []
    app.register_menu("plan_decision", lambda: plan_letter.choice_menu(got.append))
    app.open_menu("plan_decision")
    assert app._menu_visible
    app._menu_key("right")
    app._menu_key("right")
    app._menu_key("enter")
    assert got == ["go"]
    assert not app._menu_visible

    got3 = []
    app.register_menu("plan_decision", lambda: plan_letter.choice_menu(got3.append))
    app.open_menu("plan_decision")
    app._menu_key("escape")
    assert got3 == ["stop"]
    assert not app._menu_visible


def test_plan_choice_classic_details_then_go(monkeypatch, capsys):
    import master_ai

    monkeypatch.setattr(master_ai, "_SENSEI_APP", None)
    answers = iter(["details", "go"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    choice, edit = master_ai._plan_choice(PLAN, "clean up and send")
    assert (choice, edit) == ("go", "")
    out = capsys.readouterr().out
    assert "PLAN LETTER" in out
    assert "WHAT I'LL DO" in out


def test_plan_choice_classic_edit_returns_note(monkeypatch):
    import master_ai

    monkeypatch.setattr(master_ai, "_SENSEI_APP", None)
    answers = iter(["edit", "use a different folder"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    choice, edit = master_ai._plan_choice(PLAN, "clean up")
    assert (choice, edit) == ("edit", "use a different folder")


def test_plan_choice_tui_go_ahead(monkeypatch, capsys):
    import master_ai

    class FakeApp:
        def open_menu(self, name):
            q = master_ai._PLAN_DECISION_QUEUE
            assert q is not None
            m = plan_letter.choice_menu(q.put)
            m.handle_key("right")
            m.handle_key("right")
            m.handle_key("enter")

        def run_in_terminal(self, fn):
            return fn()

    monkeypatch.setattr(master_ai, "_SENSEI_APP", FakeApp())
    monkeypatch.setattr(master_ai, "_PLAN_DECISION_QUEUE", None)
    choice, edit = master_ai._plan_choice(PLAN, "clean up and send")
    assert (choice, edit) == ("go", "")
    assert "PLAN LETTER" in capsys.readouterr().out


def test_handle_plan_go_executes_original_structured_plan(monkeypatch):
    import sys
    import types

    import master_ai

    monkeypatch.setattr(
        master_ai, "_no_ai_connected", lambda: False
    )  # this test fakes the debate
    fake_sr = types.SimpleNamespace(
        _model_chat=lambda *a, **k: ("",),
        run_plan_debate=lambda *a, **k: {
            "plan": PLAN,
            "converged": True,
            "interrupted": False,
        },
    )
    fake_ps = types.SimpleNamespace(
        resolve_debate_slots=lambda *a: ("planner-a", "planner-b", "merger", "fallback")
    )
    fake_jev = types.SimpleNamespace(
        run_jev_gate=lambda *a, **k: {"gate": "ok", "annotated_plan": PLAN}
    )
    monkeypatch.setitem(sys.modules, "sensei_reasoning_loop", fake_sr)
    monkeypatch.setitem(sys.modules, "plan_slots", fake_ps)
    monkeypatch.setitem(sys.modules, "plan_jev_gate", fake_jev)
    monkeypatch.setattr(master_ai, "_plan_grounding", lambda text: "")
    monkeypatch.setattr(master_ai, "_plan_choice", lambda text, request: ("go", ""))
    calls = {}

    def fake_execute(request, text, history):
        calls["request"] = request
        calls["text"] = text
        calls["history"] = history
        return "executed"

    monkeypatch.setattr(master_ai, "execute_approved_plan", fake_execute)
    monkeypatch.setattr(master_ai, "save_mode", lambda mode: None)
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None)
    monkeypatch.setattr(master_ai, "TTS_ENABLED", False)

    history = []
    out = master_ai._handle_plan(history, "do the cleanup")
    assert out == "executed"
    assert calls["request"] == "do the cleanup"
    assert calls["text"] == PLAN
    assert calls["history"] is history
    assert master_ai.PENDING_PLAN_TEXT == ""
    assert master_ai.PENDING_PLAN_REQUEST == ""
