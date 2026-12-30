"""Two fixes driven by the 2026-12-16 slowness report and the /model warning.

Tests call the real functions. No source grepping, no network.
"""

import time

import master_ai

RUN_BLOCK = "[RUN RESULT]\nCommand: ls\nOutput: alpha\n"
READ_BLOCK = "[File contents]\n--- a.py ---\nprint(1)\n"
USER = "please review this"
SYSTEM = "you are master ai"


# ── 1. request size ────────────────────────────────────────────────────────


def _messages():
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": USER},
        {"role": "user", "content": RUN_BLOCK},
        {"role": "user", "content": READ_BLOCK},
        {"role": "user", "content": "I mentioned [RUN RESULT] in prose."},
        {"role": "user", "content": None},
        "not a message",
    ]


def test_cloud_request_size_counts_all_text_and_only_real_tool_blocks():
    total, tool = master_ai._cloud_request_size(_messages())
    expected_total = sum(
        len(m["content"])
        for m in _messages()[:6]
        if isinstance(m, dict) and isinstance(m.get("content"), str)
    )
    assert total == expected_total
    assert tool == len(RUN_BLOCK) + len(READ_BLOCK)
    assert "RUN RESULT" not in str((total, tool))


def test_cloud_request_size_handles_empty_and_big_payloads():
    assert master_ai._cloud_request_size([]) == (0, 0)
    assert master_ai._cloud_request_size(None) == (0, 0)
    big = {"role": "user", "content": "[RUN RESULT]\n" + "x" * 50_000}
    total, tool = master_ai._cloud_request_size([big])
    assert total == tool == len(big["content"])


def test_ask_cloud_logs_one_request_size_line_without_content(monkeypatch):
    captured = []
    monkeypatch.setattr(master_ai, "log", lambda msg: captured.append(str(msg)))
    monkeypatch.setattr(master_ai, "_check_cloud_send_allowed", lambda: (True, ""))
    monkeypatch.setattr(master_ai, "_cloud_allowed", lambda p: True)
    monkeypatch.setattr(master_ai, "_hedge_enabled", lambda: False)
    monkeypatch.setattr(master_ai, "ask_cloud_nvidia", lambda msgs: "answer")
    monkeypatch.setattr(master_ai, "harvest", None)

    msgs = _messages()
    assert master_ai.ask_cloud(msgs, "nvidia") == "answer"
    size_lines = [m for m in captured if m.startswith("CLOUD_REQUEST_SIZE:")]
    assert len(size_lines) == 1
    total, tool = master_ai._cloud_request_size(msgs)
    assert f"total_chars={total}" in size_lines[0]
    assert f"tool_chars={tool}" in size_lines[0]
    assert USER not in captured[0] and "alpha" not in captured[0]


def test_each_raced_lane_logs_its_own_request_size(monkeypatch):
    captured = []
    monkeypatch.setattr(master_ai, "log", lambda msg: captured.append(str(msg)))
    master_ai._LANE_SLUGS.clear()

    def lane(messages):
        return "lane answer"

    won = master_ai._race_first_answer(
        lane,
        "nvidia",
        [("meta::muse-spark-1.3", lane)],
        [{"role": "user", "content": USER}],
        time.time() + 5,
    )
    assert won and won[1] in ("nvidia", "meta::muse-spark-1.3")
    size_lines = [m for m in captured if m.startswith("CLOUD_REQUEST_SIZE:")]
    assert len(size_lines) == 2


# ── 2. ollama-cloud key check ──────────────────────────────────────────────


def test_key_ready_uses_env_reader_for_ollama_cloud(monkeypatch):
    monkeypatch.setattr(master_ai, "_ollama_cloud_key", lambda: "ollama-secret")
    monkeypatch.setattr(master_ai, "load_keys", lambda: {})
    assert master_ai._model_key_ready("ollama-cloud") is True


def test_key_ready_false_when_env_reader_is_empty(monkeypatch):
    monkeypatch.setattr(master_ai, "_ollama_cloud_key", lambda: "")
    monkeypatch.setattr(master_ai, "load_keys", lambda: {"ollama-cloud": "stale"})
    assert master_ai._model_key_ready("ollama-cloud") is False


def test_key_ready_still_uses_keychain_for_other_providers(monkeypatch):
    monkeypatch.setattr(master_ai, "load_keys", lambda: {"meta": "real-key"})
    assert master_ai._model_key_ready("meta") is True
    monkeypatch.setattr(master_ai, "load_keys", lambda: {})
    assert master_ai._model_key_ready("groq") is False


def test_key_ready_uses_env_reader_for_opencode_go(monkeypatch):
    monkeypatch.setattr(master_ai, "_opencode_go_key", lambda: "go-secret")
    monkeypatch.setattr(master_ai, "load_keys", lambda: {})
    assert master_ai._model_key_ready("opencode-go") is True


class _FakeActiveFile:
    def __init__(self):
        self.written = []

    def write_text(self, value):
        self.written.append(value)


def _pin(monkeypatch, key):
    fake = _FakeActiveFile()
    monkeypatch.setattr(
        master_ai, "_resolve_model_choice", lambda c: "ollama-cloud::kimi-k3"
    )
    monkeypatch.setattr(master_ai, "_set_pinned_model", lambda v: None)
    monkeypatch.setattr(master_ai, "ACTIVE_MODEL_FILE", fake)
    monkeypatch.setattr(master_ai, "_ollama_cloud_key", lambda: key)
    monkeypatch.setattr(master_ai, "load_keys", lambda: {})
    return fake, master_ai._pin_model_choice("ollama-cloud::kimi-k3")


def test_pin_reports_ready_when_env_has_the_key(monkeypatch):
    fake, (ok, msg) = _pin(monkeypatch, "ollama-secret")
    assert ok is True and fake.written == ["ollama-cloud::kimi-k3"]
    assert "key:ollama-cloud ready" in msg
    assert "not saved" not in msg


def test_pin_reports_not_saved_when_no_key_anywhere(monkeypatch):
    _fake, (ok, msg) = _pin(monkeypatch, "")
    assert ok is True
    assert "key:ollama-cloud not saved" in msg
