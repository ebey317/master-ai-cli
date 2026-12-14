"""The to-do list: ticked done items, one highlighted current item, fits."""

import re

import glyphs
import todo_view as tv

ANSI = re.compile(r"\x1b\[[0-9;]*m")
TASKS = [
    {"text": "find where Ollama keeps its models", "done": True},
    {"text": "measure ~/.hermes", "done": True},
    {"text": "explain what is using the space", "done": False},
    {"text": "offer what can safely go", "done": False},
]


def _plain(**kw):
    return [ANSI.sub("", l) for l in tv.render(TASKS, **kw).split("\n")]


def test_header_counts_done_items():
    assert "TASKS" in _plain(width=70)[0] and "2/4 done" in _plain(width=70)[0]


def test_done_items_are_ticked_and_only_the_first_open_item_is_current():
    rows = _plain(width=70)[1:]
    assert [r.split("─ ", 1)[1][0] for r in rows] == ["✔", "✔", "▶", "○"]
    assert rows[-1].strip().startswith("└─")


def test_numbered_for_the_task_command_and_long_items_fit():
    long = [{"text": "x " * 80, "done": False}]
    assert all(
        glyphs.cols(ANSI.sub("", l)) <= 50
        for l in tv.render(long, width=50).split("\n")
    )
    assert "1. find where" in _plain(width=70, numbered=True)[1]


def test_a_finished_list_makes_way_for_a_new_one():
    assert tv.fresh_list([{"text": "a", "done": True}])
    assert not tv.fresh_list(TASKS)
    assert not tv.fresh_list([])


def test_task_add_after_a_finished_list_starts_fresh(tmp_path, monkeypatch):
    import master_ai as m

    monkeypatch.setattr(m, "TASKS_FILE", tmp_path / "tasks.json")
    m.save_tasks([{"text": "old", "done": True}])
    m.handle_task_cmd("task add new thing")
    assert m.load_tasks() == [{"text": "new thing", "done": False}]
