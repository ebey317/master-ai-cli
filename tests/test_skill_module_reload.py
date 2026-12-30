"""A long-running server must see updated in-folder skill helpers."""

import sys

import pytest

import skill_runtime

HELPER = "hy4_reload_helper"
OUTSIDE = "hy4_reload_outside"


@pytest.fixture
def skills_root(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    skill = root / "skill-reload"
    skill.mkdir(parents=True)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    sys.modules.pop(HELPER, None)
    sys.modules.pop(OUTSIDE, None)
    monkeypatch.setattr(skill_runtime, "SKILLS_ROOT", root)
    return root, skill, outside_dir


def _write_recipe(skill, outside_dir, call):
    (outside_dir / f"{OUTSIDE}.py").write_text(
        "VALUE = 'outside-v1'\n", encoding="utf-8"
    )
    (skill / "recipe.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
        f"sys.path.insert(0, {str(outside_dir)!r})\n"
        "from skill_runtime import END, Step\n"
        f"import {HELPER}\n"
        f"import {OUTSIDE}\n"
        "def step(state, params):\n"
        f"    return {{'next': END, 'state_update': {{'message': {HELPER}.{call}(), "
        f"'outside': {OUTSIDE}.VALUE}}}}\n"
        "STEPS = [Step('start', step)]\n"
        "ENTRYPOINT = 'start'\n",
        encoding="utf-8",
    )


def test_load_skill_runs_changed_helper_without_server_restart(skills_root):
    root, skill, outside_dir = skills_root
    (skill / f"{HELPER}.py").write_text(
        "def greet():\n    return 'v1'\n", encoding="utf-8"
    )
    _write_recipe(skill, outside_dir, "greet")

    first = skill_runtime.run_skill("skill-reload", {}, session_id="first")
    assert first.data["message"] == "v1"
    assert first.data["outside"] == "outside-v1"

    outside_before = sys.modules[OUTSIDE]
    outside_before.MARKER = "kept"

    # Simulate a skill update: helper gains a function and the recipe calls it.
    (skill / f"{HELPER}.py").write_text(
        "def greet():\n    return 'v1'\n\ndef new_greet():\n    return 'v2'\n",
        encoding="utf-8",
    )
    _write_recipe(skill, outside_dir, "new_greet")

    second = skill_runtime.run_skill("skill-reload", {}, session_id="second")
    assert second.data["message"] == "v2", "stale helper module was reused"

    # The unrelated module lives outside the skill folder: untouched.
    assert sys.modules[OUTSIDE] is outside_before
    assert getattr(sys.modules[OUTSIDE], "MARKER", None) == "kept"
