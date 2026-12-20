import importlib.util
import json
import sys
from pathlib import Path

import pytest

# Load master_ai from this worktree (the full suite may already have cached
# ~/scripts/master_ai.py, which is the live symlink, under the name master_ai).
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_spec = importlib.util.spec_from_file_location(
    "master_ai_reasoning_auto_under_test", _ROOT / "master_ai.py"
)
assert _spec is not None and _spec.loader is not None
master_ai = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = master_ai
_spec.loader.exec_module(master_ai)


@pytest.fixture(autouse=True)
def _no_plan_mode(monkeypatch):
    # The production path intentionally treats MODE="plan" as high. These
    # unit tests exercise auto-classification for ordinary requests, so the
    # imported module's default mode must not leak into them.
    monkeypatch.setattr(master_ai, "MODE", None)


@pytest.mark.parametrize(
    ("text", "mode", "expected"),
    [
        ("plan the migration across three services", None, "high"),
        ("debug this traceback and fix the failing test", None, "high"),
        ("edit the auth handler to add a null check", None, "medium"),
        ("write a python script that reads a csv and aggregates rows", None, "medium"),
        ("what time is it", None, "low"),
        ("hello", None, "low"),
        ("how do I debug a slow startup", None, "high"),
        ("what is the weather", None, "low"),
        ("plan the migration", "plan", "high"),
    ],
)
def test_auto_classifies_per_task(monkeypatch, text, mode, expected):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "auto")
    assert master_ai._resolve_reasoning_level(text, mode) == expected


def test_auto_falls_back_to_medium_for_unknown_request(monkeypatch):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "auto")
    assert (
        master_ai._resolve_reasoning_level(
            "compose a nuanced essay about the nature of human grief"
        )
        == "medium"
    )


def test_explicit_level_wins(monkeypatch):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "high")
    assert master_ai._resolve_reasoning_level("what time is it") == "high"
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "max")
    assert master_ai._resolve_reasoning_level("what time is it") == "max"


def test_effort_param_maps_off_and_max(monkeypatch):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "off")
    assert master_ai._reasoning_effort_param("debug this traceback") == "none"
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "max")
    assert master_ai._reasoning_effort_param("plan the migration") == "max"


def test_effort_param_resolves_auto(monkeypatch):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "auto")
    assert master_ai._reasoning_effort_param("what time is it") == "low"
    assert master_ai._reasoning_effort_param("edit the auth handler") == "medium"
    assert master_ai._reasoning_effort_param("debug this traceback") == "high"


def test_status_label_shows_auto_effective_level(monkeypatch):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "auto")
    monkeypatch.setattr(master_ai, "_REASONING_AUTO_TEXT", "debug this traceback")
    assert master_ai._reasoning_status_label() == "auto:high"


def test_last_user_text_extracts_list_content():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": [{"type": "text", "text": "hello there"}]},
    ]
    assert master_ai._last_user_text_from_messages(messages) == "hello there"


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b'{"choices":[{"message":{"content":"ok"}}]}'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("what time is it", "low"),
        ("edit the auth handler", "medium"),
        ("debug this traceback", "high"),
    ],
)
def test_zen_payload_uses_auto_level_for_request(monkeypatch, text, expected):
    monkeypatch.setattr(master_ai, "_reasoning_level", lambda force=False: "auto")
    monkeypatch.setattr(master_ai, "_cloud_allowed", lambda key: True)
    seen = {}

    def fake_urlopen(req, timeout=None):
        seen["payload"] = json.loads(req.data)
        return _FakeResponse()

    monkeypatch.setattr(master_ai.urllib.request, "urlopen", fake_urlopen)
    assert (
        master_ai._ask_opencode_zen(
            [{"role": "user", "content": text}], "test-model", "test"
        )
        == "ok"
    )
    assert seen["payload"]["reasoning_effort"] == expected
