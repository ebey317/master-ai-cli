"""A bare number typed right after `skill list` or `skill inbox` means "that
one" (2026-12-26, Lijah: "I should be able to put the number in the chat box
and it knows."). Oracle: the two REPL handlers it must delegate to
(_handle_skill_cmd / _handle_skill_inbox) and the exact TTL/kind state the
listing functions set — not the handlers' own internals, which are out of
scope here."""

import time

import pytest

import master_ai


@pytest.fixture(autouse=True)
def reset_state():
    master_ai._LAST_NUMBERED_LIST["kind"] = None
    master_ai._LAST_NUMBERED_LIST["at"] = 0.0
    yield
    master_ai._LAST_NUMBERED_LIST["kind"] = None
    master_ai._LAST_NUMBERED_LIST["at"] = 0.0


@pytest.fixture()
def spies(monkeypatch):
    calls = {"skill_cmd": [], "skill_inbox": []}
    monkeypatch.setattr(
        master_ai,
        "_handle_skill_cmd",
        lambda cmd, history: calls["skill_cmd"].append((cmd, history)),
    )
    monkeypatch.setattr(
        master_ai,
        "_handle_skill_inbox",
        lambda rest: calls["skill_inbox"].append(rest),
    )
    return calls


def test_a_number_after_skill_list_runs_that_skill(spies):
    master_ai._LAST_NUMBERED_LIST["kind"] = "skill_list"
    master_ai._LAST_NUMBERED_LIST["at"] = time.time()
    history = [{"role": "system", "content": "s"}]

    handled = master_ai._resolve_bare_numbered_choice("3", history)

    assert handled is True
    assert spies["skill_cmd"] == [("skill run 3", history)]
    assert spies["skill_inbox"] == []


def test_a_number_after_skill_inbox_saves_that_draft(spies):
    master_ai._LAST_NUMBERED_LIST["kind"] = "skill_inbox"
    master_ai._LAST_NUMBERED_LIST["at"] = time.time()

    handled = master_ai._resolve_bare_numbered_choice("5", [])

    assert handled is True
    assert spies["skill_inbox"] == [["save", "5"]]
    assert spies["skill_cmd"] == []


def test_it_only_fires_once_per_list_shown(spies):
    master_ai._LAST_NUMBERED_LIST["kind"] = "skill_list"
    master_ai._LAST_NUMBERED_LIST["at"] = time.time()

    assert master_ai._resolve_bare_numbered_choice("3", []) is True
    # The second bare number has nothing pending anymore — it must NOT
    # silently re-fire against the same, already-used list.
    assert master_ai._resolve_bare_numbered_choice("3", []) is False
    assert len(spies["skill_cmd"]) == 1


def test_nothing_shown_yet_leaves_a_number_alone(spies):
    assert master_ai._resolve_bare_numbered_choice("3", []) is False
    assert spies["skill_cmd"] == spies["skill_inbox"] == []


def test_non_numeric_text_is_never_treated_as_a_choice(spies):
    master_ai._LAST_NUMBERED_LIST["kind"] = "skill_list"
    master_ai._LAST_NUMBERED_LIST["at"] = time.time()

    assert master_ai._resolve_bare_numbered_choice("build skill three", []) is False
    assert spies["skill_cmd"] == spies["skill_inbox"] == []
    # And the pending choice survives that miss, so a real number right
    # after still resolves against the same list.
    assert master_ai._resolve_bare_numbered_choice("3", []) is True


def test_an_old_list_expires_and_stops_answering_bare_numbers(spies):
    master_ai._LAST_NUMBERED_LIST["kind"] = "skill_inbox"
    master_ai._LAST_NUMBERED_LIST["at"] = time.time() - (
        master_ai._LAST_NUMBERED_LIST_TTL_S + 1
    )

    assert master_ai._resolve_bare_numbered_choice("3", []) is False
    assert spies["skill_cmd"] == spies["skill_inbox"] == []


def test_skill_list_sets_the_pending_choice_to_skill_list(monkeypatch, capsys):
    import skill_library

    monkeypatch.setattr(skill_library, "installed_skills", lambda: [])
    master_ai._handle_skill_cmd("skill list", [])
    assert master_ai._LAST_NUMBERED_LIST["kind"] == "skill_list"


def test_skill_inbox_sets_the_pending_choice_only_when_drafts_exist(
    monkeypatch, capsys
):
    import idle_reflect

    monkeypatch.setattr(idle_reflect, "list_drafts", lambda: [])
    monkeypatch.setattr(idle_reflect, "list_auto_added", lambda: [])
    monkeypatch.setattr(idle_reflect, "list_notes", lambda: [])
    monkeypatch.setattr(idle_reflect, "list_findings", lambda: [])
    master_ai._skill_inbox_listing()
    assert master_ai._LAST_NUMBERED_LIST["kind"] is None
