"""Guard: the baked-in orchestration prompt must not tell the model to use a
skill that is not installed.

The old JOB APPLICATION INTENT block emitted RUN_SKILL: apply-job-session.
That skill is absent from this build, so the block now explicitly forbids it
and asks for candidate URLs / a research-vs-prepare decision instead. This
test fails if the prompt reverts to an imperative example for the missing skill.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestJobApplicationPrompt(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / "orchestration.py").read_text(encoding="utf-8")

    def test_no_imperative_apply_job_session_directive(self):
        offenders = [
            line
            for line in self.source.splitlines()
            if "RUN_SKILL: apply-job-session" in line and "do NOT emit" not in line
        ]
        self.assertEqual(
            offenders,
            [],
            "prompt contains an imperative RUN_SKILL: apply-job-session example",
        )

    def test_prompt_states_skill_missing_and_safe_fallback(self):
        self.assertTrue(
            "that skill is not installed in this build" in self.source,
            "missing missing-skill notice",
        )
        self.assertTrue(
            "no auto-apply" in self.source and "skill available here" in self.source,
            "missing no-auto-apply notice",
        )
        self.assertTrue(
            "ASK ONE clarifying question for the candidate" in self.source,
            "missing clarifying-question fallback",
        )


if __name__ == "__main__":
    unittest.main()
