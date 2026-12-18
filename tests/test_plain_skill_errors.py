"""A skill that is not installed must produce a plain sentence, not a Python error."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatch  # noqa: E402


def test_missing_skill_names_what_is_installed(tmp_path, monkeypatch):
    skills = tmp_path / ".master_ai_skills"
    (skills / "real-skill").mkdir(parents=True)
    (skills / "real-skill" / "recipe.py").write_text("STEPS = []")
    (skills / "ghost").mkdir()  # only a log file, no recipe
    (skills / "ghost" / "audit_log.jsonl").write_text("{}")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    msg = dispatch._plain_skill_error("ghost", RuntimeError("no recipe.py in /x/ghost"))
    assert "not installed" in msg and "real-skill" in msg
    assert "ghost" in msg.split("Installed skills:")[0]
    assert "Error" not in msg and "SkillSchema" not in msg


def test_other_failures_stay_plain_but_keep_the_reason():
    msg = dispatch._plain_skill_error("x", ValueError("bad input"))
    assert msg == "The skill 'x' could not run: bad input"
