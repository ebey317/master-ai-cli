"""The daily update must be built from real evidence: commits, notes, chats.

Each test builds a throw-away git repo / folders with known contents, so the
expected answer comes from how the fixture was built, not from the code under
test. The wrong behaviours these catch: a commit filed under the wrong layer,
yesterday's work shown as today's, a stale note or backup file counted, the
same note counted twice through a symlinked folder, and the daily toggle
showing the digest more than once a day.
"""

import os
import subprocess
import time
from pathlib import Path

import daily_update as du
import glyphs

NOW = time.time()
DAY = 86400


def _git(repo, *args, when=None):
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    if when is not None:
        stamp = f"{int(when)} +0000"
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = stamp
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, env=env, capture_output=True
    )


def _commit(repo, subject, files, when):
    for name in files:
        f = Path(repo) / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{subject}\n{time.time_ns()}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", subject, when=when)


def _sources(tmp_path, repo):
    return {
        "repos": [("Test repo", repo)],
        "note_dirs": [tmp_path / "notes"],
        "note_files": [],
        "skills_dir": tmp_path / "skills",
        "chats_dir": tmp_path / "chats",
    }


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


def test_each_commit_lands_in_the_layer_its_files_belong_to(tmp_path):
    repo = _repo(tmp_path)
    t = NOW - 600
    _commit(repo, "Retry stalled replies", ["dispatch.py", "master_ai.py"], t)
    _commit(repo, "New slash menu", ["sensei_tui.py"], t + 1)
    _commit(repo, "Mic opens again", ["ptt_pynput.py"], t + 2)
    _commit(repo, "Only a test", ["tests/test_x.py"], t + 3)
    _commit(repo, "Plan notes", ["PLAN.md"], t + 4)
    data = du.collect(NOW - DAY, _sources(tmp_path, repo))
    got = {k: [c["subject"] for c in v] for k, v in data["layers"].items()}
    assert got["harness"] == ["Retry stalled replies"]
    assert got["interface"] == ["New slash menu"]
    assert got["services"] == ["Mic opens again"]
    assert got["tests"] == ["Only a test"]
    assert got["context"] == ["Plan notes"]


def test_a_commit_with_code_and_tests_counts_as_code(tmp_path):
    assert du.commit_layer(["dispatch.py", "tests/test_dispatch.py"]) == "harness"
    assert du.commit_layer(["tests/a.py", "test_b.py"]) == "tests"


def test_today_leaves_out_three_day_old_work_and_week_keeps_it(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, "Old work", ["master_ai.py"], NOW - 3 * DAY)
    _commit(repo, "New work", ["master_ai.py"], NOW - 60)
    src = _sources(tmp_path, repo)
    today = du.collect(du.window_start("today", NOW), src)
    week = du.collect(du.window_start("week", NOW), src)
    assert [c["subject"] for c in today["layers"]["harness"]] == ["New work"]
    assert {c["subject"] for c in week["layers"]["harness"]} == {"Old work", "New work"}


def test_notes_show_when_changed_and_skip_old_backup_and_duplicate_paths(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "fresh.md").write_text(
        "---\nname: fresh\ndescription: A fresh rule\n---\nbody"
    )
    (notes / "stale.md").write_text("# Stale")
    os.utime(notes / "stale.md", (NOW - 5 * DAY,) * 2)
    (notes / "fresh.md.bak-1").write_text("old copy")
    (notes / "MEMORY.md").write_text("index")
    (notes / "plain.md").write_text("- a loose bullet\n# Real heading\n")
    link = tmp_path / "MD"
    link.symlink_to(notes)
    skills = tmp_path / "skills" / "tidy-up"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("---\ndescription: Tidies things\n---\n")
    repo = _repo(tmp_path)
    src = _sources(tmp_path, repo)
    src["note_dirs"] = [notes, link]
    found = {n["name"]: n["desc"] for n in du.collect(NOW - DAY, src)["notes"]}
    assert found == {
        "fresh.md": "A fresh rule",
        "plain.md": "Real heading",
        "tidy-up": "Tidies things",
    }


def test_threads_list_recent_chats_by_title(tmp_path):
    chats = tmp_path / "chats"
    chats.mkdir()
    (chats / "1.chat").write_text(
        "[2026-12-19 10:38 PM] You: count my skills\nAI: 12\n"
    )
    (chats / "2.chat").write_text("[2026-12-01 1:00 PM] Pupil session — old\n")
    os.utime(chats / "2.chat", (NOW - 9 * DAY,) * 2)
    repo = _repo(tmp_path)
    data = du.collect(NOW - DAY, _sources(tmp_path, repo))
    assert [t["title"] for t in data["threads"]] == ["count my skills"]


def test_render_names_every_layer_with_items_and_caps_long_lists(tmp_path):
    repo = _repo(tmp_path)
    for i in range(9):
        _commit(repo, f"Fix number {i}", [f"mod{i}.py"], NOW - 100 + i)
    out = du.render(du.collect(NOW - DAY, _sources(tmp_path, repo)), "today")
    assert "9 code changes across 1 layer" in out
    assert "Harness" in out and "Interface" not in out
    assert "(Test repo " in out
    assert f"… +{9 - du.MAX_PER_LAYER} more" in out


def test_an_empty_window_says_so_instead_of_printing_blank_layers(tmp_path):
    repo = _repo(tmp_path)
    out = du.render(du.collect(NOW - DAY, _sources(tmp_path, repo)), "today")
    assert "Nothing changed in this window." in out


def test_layer_icons_are_two_columns_wide_so_the_names_line_up():
    assert all(glyphs.cols(icon) == 2 for icon, _n, _w in du.LAYERS.values())


def test_daily_toggle_round_trips_and_keeps_other_settings(tmp_path):
    settings = tmp_path / "settings"
    settings.write_text("NO_MOUSE=1\n")
    assert du.daily_enabled(settings) is False
    du.set_daily(True, settings)
    assert du.daily_enabled(settings) is True
    du.set_daily(False, settings)
    assert du.daily_enabled(settings) is False
    assert "NO_MOUSE=1" in settings.read_text()
    assert settings.read_text().count(du.SETTING_KEY) == 1


def test_the_daily_digest_is_due_once_per_day(tmp_path):
    state = tmp_path / "last"
    assert du.due_today(state, NOW) is True
    du.mark_shown(state, NOW)
    assert du.due_today(state, NOW) is False
    assert du.due_today(state, NOW + 2 * DAY) is True


def test_the_updates_command_prints_a_digest_and_flips_the_toggle(
    tmp_path, monkeypatch, capsys
):
    """/updates is wired to the module: bare shows today, on/off write the setting."""
    import master_ai

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    master_ai._handle_updates("/updates", "updates")
    assert "What changed — today" in capsys.readouterr().out
    master_ai._handle_updates("/updates week", "updates week")
    assert "the last 7 days" in capsys.readouterr().out
    master_ai._handle_updates("/updates on", "updates on")
    assert du.daily_enabled(tmp_path / ".master_ai_settings") is True
    assert "Daily update is on" in capsys.readouterr().out
    master_ai._handle_updates("/updates off", "updates off")
    assert du.daily_enabled(tmp_path / ".master_ai_settings") is False
    master_ai._handle_updates("/updates bogus", "updates bogus")
    assert "Usage:" in capsys.readouterr().out
