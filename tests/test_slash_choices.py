"""Slash commands that need a name must offer the real names as a pick list.

Lijah (2026-12-20): he does not want to type to choose an option; Hermes
completes arguments for you. Wrong behaviours caught: an empty list that opens
a useless menu, an index that counts only open tasks (the handler counts the
whole list, so the wrong task would be completed), enable offering hooks that
are already on, and a draft that cannot actually be opened by the value shown.
Oracle: the real command handlers (_handle_skill_inbox, handle_task_cmd, hooks).
"""

from pathlib import Path

import pytest

import idle_reflect as ir
import slash_choices as sc


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def _draft(name, desc="does a thing"):
    import skill_learning as sl

    ir.save_draft(
        sl.Proposal(name=name, description=desc, body="# T\n## Steps\n1. go\n")
    )


def test_unknown_or_plain_commands_have_no_pick_list(home):
    assert sc.choices_for("mode") == []
    assert sc.choices_for("skill inbox save") == []  # nothing waiting yet


def test_skill_drafts_are_offered_by_name_with_what_they_do(home):
    _draft("alpha-skill", "first thing")
    _draft("beta-skill", "second thing")
    got = dict(sc.choices_for("skill inbox save"))
    assert (
        set(got) == {"alpha-skill", "beta-skill"}
        and got["alpha-skill"] == "first thing"
    )
    assert sc.choices_for("skill inbox drop") and sc.choices_for("skill inbox show")


def test_a_picked_draft_name_really_opens_that_draft(home, capsys):
    import master_ai

    _draft("gamma-skill")
    value = sc.choices_for("skill inbox show")[0][0]
    master_ai._handle_skill_inbox(["show", value])
    assert "gamma-skill" in capsys.readouterr().out


def test_task_done_offers_only_open_tasks_numbered_like_the_handler_counts(
    monkeypatch, tmp_path
):
    import master_ai

    monkeypatch.setattr(master_ai, "TASKS_FILE", tmp_path / "tasks.json")
    master_ai.save_tasks(
        [
            {"text": "already finished", "done": True},
            {"text": "write the report", "done": False},
            {"text": "call the plumber", "done": False},
        ]
    )
    got = sc.choices_for("task done")
    assert got == [("2", "write the report"), ("3", "call the plumber")]
    master_ai.handle_task_cmd(
        "task done " + got[1][0]
    )  # the value shown completes THAT task
    done = {t["text"]: t["done"] for t in master_ai.load_tasks()}
    assert done == {
        "already finished": True,
        "write the report": False,
        "call the plumber": True,
    }


def test_hooks_enable_offers_only_off_hooks_and_disable_only_on_hooks(monkeypatch):
    import hooks

    class H:
        def __init__(self, id, enabled):
            self.id, self.enabled, self.kind = id, enabled, "post-edit"

    monkeypatch.setattr(
        hooks, "list_hooks", lambda: [H("on-one", True), H("off-one", False)]
    )
    assert [v for v, _ in sc.choices_for("hooks enable")] == ["off-one"]
    assert [v for v, _ in sc.choices_for("hooks disable")] == ["on-one"]


def test_subagents_are_offered_and_only_run_needs_more_text(monkeypatch):
    import subagent_registry

    class A:
        def __init__(self, name, description):
            self.name, self.description = name, description

    monkeypatch.setattr(
        subagent_registry,
        "list_subagents",
        lambda: [A("code_reviewer", "reviews code")],
    )
    assert sc.choices_for("agents inspect") == [("code_reviewer", "reviews code")]
    assert sc.choices_for("agents run") == [("code_reviewer", "reviews code")]
    assert sc.needs_more_text("agents run") is True
    assert sc.needs_more_text("agents inspect") is False


def test_a_source_that_breaks_gives_an_empty_list_not_a_crash(monkeypatch):
    import hooks

    def boom():
        raise RuntimeError("hooks file unreadable")

    monkeypatch.setattr(hooks, "list_hooks", boom)
    assert sc.choices_for("hooks enable") == []


# ---- the menu and the TUI wiring --------------------------------------------------------


def test_a_value_list_shows_names_without_a_slash_and_a_command_list_keeps_it():
    import settings_menu

    values = settings_menu.OptionsMenu(
        " /x ", [("my-draft", "does a thing")], lambda v: None, prefix=""
    )
    commands = settings_menu.OptionsMenu(
        " /x ", [("mode plan", "plans")], lambda v: None
    )
    assert values.render_lines()[0][1].startswith("> my-draft")
    assert commands.render_lines()[0][1].startswith("> /mode plan")


class _Buf:
    def __init__(self):
        self.document = None

    def cancel_completion(self):
        pass


class _Input:
    def __init__(self):
        self.buffer, self.text = _Buf(), "typed junk"


def _stub_app(monkeypatch):
    """A SenseiApp with only the pieces the menu code touches, so the REAL methods run."""
    import sensei_tui

    app = sensei_tui.SenseiApp.__new__(sensei_tui.SenseiApp)
    app._input, app._menu, app._menu_visible = _Input(), None, False
    app._app = type("A", (), {"invalidate": lambda self: None})()
    ran, drawn = [], []
    app._run_menu_command = ran.append
    app._draw_menu = lambda: drawn.append(1)
    return sensei_tui, app, ran, drawn


def test_choosing_a_payload_command_with_real_values_opens_a_pick_list_not_a_typing_box(
    home, monkeypatch
):
    sensei_tui, app, ran, drawn = _stub_app(monkeypatch)
    _draft("pick-me", "a draft")
    assert app._insert_payload_command("skill inbox save") is True
    assert drawn and app._menu is not None and app._menu_visible
    assert app._input.text == ""  # the half-typed text is gone
    assert [c for c, _ in app._menu.options] == ["pick-me"]
    app._menu.handle_key("enter")  # arrow-free pick of the first value
    assert ran == ["skill inbox save pick-me"]


def test_with_nothing_to_pick_the_old_typed_flow_still_runs(home, monkeypatch):
    sensei_tui, app, ran, drawn = _stub_app(monkeypatch)
    assert (
        app._insert_payload_command("skill inbox save") is True
    )  # still a payload command
    assert app._menu is None and not drawn  # no empty menu
    assert (
        app._input.buffer.document.text == "skill inbox save "
    )  # cursor waits for typing


def test_agents_run_puts_the_picked_name_in_the_box_for_the_task(monkeypatch):
    import subagent_registry

    class A:
        name, description = "code_reviewer", "reviews code"

    monkeypatch.setattr(subagent_registry, "list_subagents", lambda: [A()])
    sensei_tui, app, ran, drawn = _stub_app(monkeypatch)
    app._insert_payload_command("agents run")
    app._menu.handle_key("enter")
    assert ran == []  # not run yet: it still needs a task
    assert app._input.buffer.document.text == "agents run code_reviewer "


def test_note_inbox_save_and_drop_offer_the_waiting_notes_by_id(home):
    ir.reflect_pass([], lambda m: "=== NOTE ===\nFACT: Prefers plain updates\n")
    ((nid, _),) = ir.list_notes()
    for command in ("note inbox save", "note inbox drop"):
        assert sc.choices_for(command) == [(nid, "Prefers plain updates")]


def test_review_inbox_drop_offers_the_waiting_findings(tmp_path, monkeypatch):
    from pathlib import Path

    import idle_reflect as ir
    import slash_choices

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    d = tmp_path / ".master_ai_skills" / "old-deploy"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        "---\nname: old-deploy\ndescription: x\n---\ncd ~/projects/retired-app\n"
    )
    (fid,) = ir.review_pass(
        [], lambda m: "", skills_root=tmp_path / ".master_ai_skills"
    )
    assert [v for v, _ in slash_choices.choices_for("review inbox drop")] == [fid]
