"""A skill turned off on the web app's Skills page (disabled.json) is really off:
Sensei won't run it, list it, or find it for `use skill`."""

import json

import pytest

import skill_runtime


@pytest.fixture
def skills_root(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_runtime, "SKILLS_ROOT", tmp_path)
    d = tmp_path / "pdf"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: pdf\ndescription: read pdfs\n---\nbody\n")
    (d / "recipe.py").write_text("STEPS = []\n")
    return tmp_path


def _turn_off(root, *names):
    (root / "disabled.json").write_text(
        json.dumps({"version": 1, "disabled": list(names)})
    )


def test_no_file_means_nothing_is_off(skills_root):
    assert skill_runtime.disabled_skills() == set()


def test_bad_file_means_nothing_is_off(skills_root):
    (skills_root / "disabled.json").write_text("{not json")
    assert skill_runtime.disabled_skills() == set()


def test_a_turned_off_skill_will_not_load(skills_root):
    _turn_off(skills_root, "pdf")
    with pytest.raises(skill_runtime.SkillNotFound, match="turned off"):
        skill_runtime.load_skill("pdf")


def test_markdown_lookup_and_inventory_skip_a_turned_off_skill(
    skills_root, monkeypatch
):
    import master_ai

    monkeypatch.setattr(master_ai, "_MARKDOWN_SKILL_DIRS", (skills_root,))
    assert master_ai._find_markdown_skill("pdf") is not None
    assert "- pdf:" in master_ai._inject_skill_inventory(force=True)

    _turn_off(skills_root, "pdf")
    assert master_ai._find_markdown_skill("pdf") is None
    assert "- pdf:" not in (master_ai._inject_skill_inventory(force=True) or "")
