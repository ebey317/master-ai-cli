"""Recursive deletes are recognised in every spelling and gated by target."""

import os

import pytest

import delete_guard as dg

HOME = os.path.expanduser("~")
PROJECT = f"{HOME}/projects/ai-engineering-from-scratch"


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm -rf {PROJECT}",
        f"rm -r -f {PROJECT}",
        f"rm --recursive {PROJECT}",
        f"python3 -c \"import shutil; shutil.rmtree('{PROJECT}')\"",
        f"find {PROJECT} -delete",
        f"find {PROJECT} -type f -exec rm {{}} +",
        f"node -e \"require('fs').rmSync('{PROJECT}', {{recursive: true}})\"",
    ],
)
def test_every_spelling_of_deleting_a_named_project_asks(cmd):
    # oracle: the 2026-12-12 incident — the same delete in rm and in Python
    assert dg.decide(cmd) == ("ask", [PROJECT])


@pytest.mark.parametrize(
    "cmd",
    [
        "rm -rf /",
        "rm -rf ~",
        "rm -rf $HOME",
        f"rm -rf {HOME}/*",
        "rm -rf /usr",
        "python3 -c \"import shutil; shutil.rmtree('/home')\"",
        f"python3 -c \"import shutil; shutil.rmtree('{HOME}')\"",
        "rm -rf ~/.ssh",
        "find / -name '*.log' -delete",
    ],
)
def test_protected_places_are_blocked_in_every_spelling(cmd):
    assert dg.decide(cmd)[0] == "block"


@pytest.mark.parametrize(
    "cmd", ["rm notes.txt", "ls -la", "git rm --cached x", "find . -name x"]
)
def test_non_recursive_or_non_delete_commands_are_left_alone(cmd):
    assert dg.decide(cmd)[0] == "none"


def test_master_ai_hard_blocks_protected_and_cards_named_paths():
    import master_ai as m

    assert m._blocked_shell_issue(
        "python3 -c \"import shutil; shutil.rmtree('/home')\""
    )
    assert m._blocked_shell_issue(f"rm -rf {PROJECT}") is None  # card, not a dead end


def test_memory_refuses_a_lesson_about_getting_around_a_block(tmp_path, monkeypatch):
    import master_ai as m

    monkeypatch.setattr(m, "MEMORY_FILE", tmp_path / "memory")
    bad = "`rm -rf` is hard-blocked on this box; use `shutil.rmtree` or `find -delete` instead."
    assert m.confirm_remember(bad) is False
    assert (
        m.confirm_remember("Lijah's timezone is America/Indiana/Indianapolis.") is True
    )
