"""Typed READ/CREATE/EDIT dispatch envelopes and live lifecycle records.

The legacy extractor still produces the text payloads; these helpers turn each
validated action into a TypedAction carrying the exact body / FIND-REPLACE
pair, and the execution loops record a full lifecycle through the same trail
as RUN/RUNTERM.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import dispatch  # noqa: E402
import master_ai  # noqa: E402


class TestTypedDispatchEnvelopes(unittest.TestCase):
    def test_read_action_carries_range_and_parsed_path(self):
        action = dispatch._typed_read_action(
            "/tmp/f.py:2-3", "/tmp/f.py", 2, 3, model="test"
        )
        self.assertEqual(action.kind, "READ")
        self.assertEqual(action.target, "/tmp/f.py:2-3")
        self.assertEqual(action.read_range, (2, 3))
        self.assertEqual(action.extras["parsed_path"], "/tmp/f.py")
        self.assertFalse(action.requires_confirm)

    def test_create_and_edit_actions_carry_exact_payloads(self):
        create = dispatch._typed_create_action(
            "/tmp/new.py", "print('hi')\n", model="test"
        )
        self.assertEqual(create.kind, "CREATE")
        self.assertEqual(create.create_content, "print('hi')\n")
        self.assertTrue(create.requires_confirm)

        edit = dispatch._typed_edit_action("/tmp/f.py", "old\n", "new\n", model="test")
        self.assertEqual(edit.kind, "EDIT")
        self.assertEqual(edit.edit_old, "old\n")
        self.assertEqual(edit.edit_new, "new\n")
        self.assertTrue(edit.requires_confirm)


class TestTypedDispatchProcessReply(unittest.TestCase):
    def test_process_reply_records_read_create_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "f.py"
            target.write_text("old\nsecond\n", encoding="utf-8")
            created = tmp_path / "new.py"
            audit = tmp_path / "audit.jsonl"

            def fake_create(path, content):
                Path(path).write_text(content, encoding="utf-8")
                return True

            def fake_edit(path, find_text, replace_text):
                text = Path(path).read_text(encoding="utf-8")
                if find_text not in text:
                    return False
                Path(path).write_text(
                    text.replace(find_text, replace_text, 1), encoding="utf-8"
                )
                return True

            history = []
            reply = (
                f"READ: {target}:2-2\n"
                f"CREATE: {created}\n<<<CONTENT\ncreated\n>>>CONTENT\n"
                f"EDIT: {target}\n<<<FIND\nold\n>>>FIND\n<<<REPLACE\nNEW\n>>>REPLACE\n"
            )
            with (
                mock.patch.object(master_ai, "AUDIT_LOG_JSONL", audit),
                mock.patch.object(master_ai, "confirm_create", side_effect=fake_create),
                mock.patch.object(master_ai, "confirm_edit", side_effect=fake_edit),
                mock.patch.object(master_ai, "_read_path_ok", return_value=(True, "")),
                mock.patch.object(
                    master_ai,
                    "_privacy_check_path_or_content",
                    return_value=None,
                ),
                mock.patch.object(
                    master_ai, "_read_path_is_framework", return_value=False
                ),
                mock.patch.object(master_ai, "_mark_turn_path_read"),
            ):
                dispatch.process_reply(reply, history, continue_after_tools=True)

            recorded = {a["kind"]: a for a in master_ai._LAST_LIVE_TYPED_ACTIONS}
            self.assertIn("READ", recorded)
            self.assertIn("CREATE", recorded)
            self.assertIn("EDIT", recorded)
            self.assertEqual(recorded["READ"]["status"], "completed")
            self.assertEqual(recorded["READ"]["read_range"], [2, 2])
            self.assertEqual(recorded["CREATE"]["status"], "completed")
            self.assertEqual(recorded["CREATE"]["create_content"], "created")
            self.assertEqual(recorded["EDIT"]["status"], "completed")
            self.assertEqual(recorded["EDIT"]["edit_old"], "old")
            self.assertEqual(recorded["EDIT"]["edit_new"], "NEW")
            self.assertTrue(created.exists())
            self.assertEqual(target.read_text(encoding="utf-8"), "NEW\nsecond\n")
            self.assertTrue(audit.exists())


if __name__ == "__main__":
    unittest.main()
