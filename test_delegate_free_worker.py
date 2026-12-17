"""Delegated work runs on a free model; the paid pinned model stays the brain.

Lijah 2026-12-16: one paid model plans and checks, free models do the bounded
hands-on work. These run the real run_subagent with ask_cloud replaced by a
recorder, so they check which provider actually gets the delegated goal.
"""

import os
import sys

os.environ["SENSEI_TUI"] = "0"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import delegate_runner  # noqa: E402
import master_ai  # noqa: E402


@pytest.fixture
def calls(monkeypatch, tmp_path):
    seen = []

    def fake_ask_cloud(messages, provider="opencode"):
        seen.append(provider)
        return "Done. Found it at a.py:1"

    monkeypatch.setattr(master_ai, "ask_cloud", fake_ask_cloud)
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "meta::muse-spark-1.3")
    monkeypatch.delenv("MASTER_AI_DELEGATE_MODEL", raising=False)
    monkeypatch.chdir(tmp_path)
    return seen


def _run(goal, tmp_path):
    return delegate_runner.run_subagent(
        goal, context={"cwd": str(tmp_path)}, max_turns=1, timeout_s=30
    )


def test_plain_goal_goes_to_free_nvidia_not_the_paid_pin(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(master_ai, "KEYS", {"nvidia": "x"})
    _run("find where the retry delay is set", tmp_path)
    assert calls == ["nvidia"]


def test_without_an_nvidia_key_falls_back_to_free_opencode(
    calls, monkeypatch, tmp_path
):
    monkeypatch.setattr(master_ai, "KEYS", {})
    _run("find where the retry delay is set", tmp_path)
    assert calls == ["opencode"]


def test_env_override_picks_the_worker(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(master_ai, "KEYS", {"nvidia": "x"})
    monkeypatch.setenv("MASTER_AI_DELEGATE_MODEL", "groq")
    _run("find where the retry delay is set", tmp_path)
    assert calls == ["groq"]


def test_higher_goal_escalates_to_the_paid_pin(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(master_ai, "KEYS", {"nvidia": "x"})
    _run("higher: redesign the retry policy", tmp_path)
    assert calls == ["meta::muse-spark-1.3"]
