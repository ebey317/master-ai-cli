"""The skill library list: what `skill` shows. Oracles: the YAML spec for the
frontmatter shapes (cross-checked with a real YAML parser), the documented
folder-order rule of _find_markdown_skill (first folder wins), and the person's
rule that bare `skill` must list what is installed, not fail in the marketplace.
All folders are temporary; the real ~/.agents, ~/.claude and ~/.master_ai_skills
are never read."""

import re

import pytest

import skill_library as lib


def _skill(base, name, frontmatter, recipe=False):
    d = base / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(frontmatter, encoding="utf-8")
    if recipe:
        (d / "recipe.py").write_text("")
    return d


@pytest.fixture
def two_folders(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    monkeypatch.setattr(lib, "_dirs", lambda: (a, b))
    return a, b


@pytest.mark.parametrize(
    "front, want",
    [
        ("---\nname: x\ndescription: Plain words here\n---\nbody", "Plain words here"),
        ('---\ndescription: "Quoted: with a colon"\n---\n', "Quoted: with a colon"),
        (
            "---\ndescription: >\n  folded line one\n  and line two\n---\n",
            "folded line one and line two",
        ),
        (
            "---\ndescription: >-\n  folded no newline\n  second\nname: x\n---\n",
            "folded no newline second",
        ),
        (
            "---\ndescription: |\n  literal one\n  literal two\n---\n",
            "literal one literal two",
        ),
        ("---\nname: x\n---\nno description here", ""),
        ("no frontmatter at all", ""),
    ],
)
def test_description_shapes(front, want):
    assert lib.description_of(front) == want


def test_folded_and_literal_descriptions_match_a_real_yaml_parser():
    yaml = pytest.importorskip("yaml")
    for front in (
        "description: >\n  one\n  two\n",
        "description: >-\n  one\n  two\n",
        "description: |\n  one\n  two\n",
        'description: "quoted value"\n',
    ):
        want = " ".join(str(yaml.safe_load(front)["description"]).split())
        assert lib.description_of("---\n" + front + "---\n") == want


def test_the_first_folder_wins_when_a_name_is_in_two(two_folders):
    a, b = two_folders
    _skill(a, "dup", "---\ndescription: from a\n---\n")
    _skill(b, "dup", "---\ndescription: from b\n---\n")
    got = {s.name: s for s in lib.installed_skills()}
    assert got["dup"].description == "from a"
    assert len([s for s in lib.installed_skills() if s.name == "dup"]) == 1


def test_folders_without_a_skill_file_and_missing_folders_are_skipped(
    two_folders, monkeypatch, tmp_path
):
    a, b = two_folders
    (a / "empty-folder").mkdir()
    (a / "stray.txt").write_text("x")
    _skill(b, "real", "---\ndescription: ok\n---\n")
    monkeypatch.setattr(lib, "_dirs", lambda: (a, b, tmp_path / "does-not-exist"))
    assert [s.name for s in lib.installed_skills()] == ["real"]


def test_a_recipe_skill_is_marked_as_runnable(two_folders):
    a, _ = two_folders
    _skill(a, "has-recipe", "---\ndescription: d\n---\n", recipe=True)
    _skill(a, "docs-only", "---\ndescription: d\n---\n")
    got = {s.name: s.runs for s in lib.installed_skills()}
    assert got == {"has-recipe": True, "docs-only": False}


def test_the_list_groups_by_folder_and_cuts_a_long_description(two_folders):
    a, b = two_folders
    _skill(a, "short", "---\ndescription: tiny\n---\n")
    _skill(b, "long", "---\ndescription: " + "word " * 60 + "\n---\n")
    text = lib.format_library()
    assert text.startswith("your skills (2)")
    assert text.index("short") < text.index("long")
    long_line = next(
        line for line in text.splitlines() if re.match(r"^\s*\d+\.\s+long\b", line)
    )
    assert long_line.rstrip().endswith("…") and len(long_line) < 28 + lib.DESC_MAX + 10


def test_an_empty_library_says_how_to_make_a_skill(two_folders):
    assert "skill learn" in lib.format_library()


def test_the_printed_numbers_match_what_skill_by_index_resolves(two_folders):
    # This is the exact bug being fixed: a person reads a number off the
    # printed list and expects `skill run <that number>` to mean the skill
    # on that line. Prove the two agree by deriving the expected name
    # straight from format_library()'s own output, not from installed_skills()
    # (which could silently drift out of the same order without this test
    # noticing).
    a, b = two_folders
    _skill(a, "alpha", "---\ndescription: a\n---\n")
    _skill(a, "beta", "---\ndescription: b\n---\n")
    _skill(b, "gamma", "---\ndescription: c\n---\n")
    text = lib.format_library()
    numbered = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(\d+)\.\s+(\S+)", line)
        if m:
            numbered[int(m.group(1))] = m.group(2)
    assert numbered == {1: "alpha", 2: "beta", 3: "gamma"}
    for n, expected_name in numbered.items():
        picked = lib.skill_by_index(n)
        assert picked is not None and picked.name == expected_name
    assert lib.skill_by_index(0) is None
    assert lib.skill_by_index(len(numbered) + 1) is None


def test_bare_skill_lists_installed_skills_and_never_touches_the_marketplace(
    two_folders, monkeypatch, capsys
):
    import master_ai
    import skill_improve_helpers

    a, _ = two_folders
    _skill(a, "alpha-skill", "---\ndescription: does the alpha thing\n---\n")

    def boom(*args, **kwargs):
        raise AssertionError("bare `skill` must not browse the marketplace")

    monkeypatch.setattr(skill_improve_helpers, "browse", boom)
    for cmd in ("skill", "skill list"):
        master_ai._handle_skill_cmd(cmd, [])
        out = capsys.readouterr().out
        assert "alpha-skill" in out and "does the alpha thing" in out
