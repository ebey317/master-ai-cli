"""Sensei's helper jobs (chat summary, chat name) ask OpenCode Go first, plainly.

2026-12-25: the old chain sent Sensei's whole agent prompt to the helper, so
Groq answered with a shell command instead of a summary, and the other lanes
404'd, rate-limited or came back empty.
"""

import json

import master_ai


class _Sent:
    def __init__(self):
        self.bodies = []


def _fake_go(monkeypatch, models, answer=None, error=None):
    sent = _Sent()
    monkeypatch.delenv("MASTER_AI_HELPER_MODEL", raising=False)
    monkeypatch.setattr(master_ai, "_opencode_go_model_catalog", lambda: models)
    monkeypatch.setattr(master_ai, "_opencode_go_key", lambda: "test-key")
    monkeypatch.setattr(master_ai, "_opencode_session_id", lambda: "s")

    def fake_completion(req, timeout):
        sent.bodies.append(json.loads(req.data))
        if error:
            raise error
        return {"choices": [{"message": {"content": answer}}]}

    monkeypatch.setattr(master_ai, "_chat_completion_json", fake_completion)
    for name in ("ask_cloud_openrouter", "ask_cloud_groq", "ask_cloud_gemini"):
        monkeypatch.setattr(master_ai, name, lambda msgs, _n=name: f"from {_n}")
    return sent


def test_summary_goes_to_a_fast_live_model_with_only_the_given_messages(monkeypatch):
    sent = _fake_go(
        monkeypatch, ["big-pro", "quick-flash", "zz-lite"], answer=" a short summary "
    )
    msgs = [
        {"role": "user", "content": "Summarize: printer offline, spooler restarted."}
    ]
    assert master_ai._ask_cloud_for_label(msgs) == "a short summary"
    assert sent.bodies[0]["model"] == "quick-flash"
    assert sent.bodies[0]["messages"] == msgs  # no agent prompt added


def test_the_env_var_pins_the_helper_model(monkeypatch):
    sent = _fake_go(monkeypatch, ["quick-flash"], answer="ok")
    monkeypatch.setenv("MASTER_AI_HELPER_MODEL", "my-choice")
    master_ai._ask_cloud_for_label([{"role": "user", "content": "x"}])
    assert sent.bodies[0]["model"] == "my-choice"


def test_a_failed_or_empty_helper_falls_back_to_the_old_chain(monkeypatch):
    _fake_go(monkeypatch, ["quick-flash"], error=OSError("network down"))
    assert (
        master_ai._ask_cloud_for_label([{"role": "user", "content": "x"}])
        == "from ask_cloud_openrouter"
    )
    _fake_go(monkeypatch, ["quick-flash"], answer="   ")
    assert (
        master_ai._ask_cloud_for_label([{"role": "user", "content": "x"}])
        == "from ask_cloud_openrouter"
    )


def test_no_fast_tier_model_means_no_helper_call(monkeypatch):
    sent = _fake_go(monkeypatch, ["big-pro", "huge-max"], answer="never")
    assert (
        master_ai._ask_cloud_for_label([{"role": "user", "content": "x"}])
        == "from ask_cloud_openrouter"
    )
    assert sent.bodies == []
