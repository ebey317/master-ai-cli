"""The backup notice and status bar must name the MODEL, not just the
provider (2026-12-13: Sensei printed "answering with backup: ollama-cloud"
while nemotron-3-super was answering for a pinned grok-4.7)."""

import time

import master_ai


def _caller(text, delay):
    """A fake `(messages, model, label)` cloud caller, wrapped the same way
    the real _ask_* callers are, so it records the model id it was given."""

    def call(messages, model, label):
        time.sleep(delay)
        return text

    return master_ai._remember_cloud_slug(call)


def test_race_files_each_lanes_model_even_when_the_loser_writes_last():
    master_ai._LANE_SLUGS.clear()
    fast_backup = _caller("real answer", 0.0)
    slow_pin = _caller("", 0.3)  # pin fails, and finishes AFTER the backup
    won = master_ai._race_first_answer(
        lambda m: slow_pin(m, "grok-4.7", "grok-4.7"),
        "opencode-go::grok-4.7",
        [("ollama-cloud", lambda m: fast_backup(m, "nemotron-3-super", "n"))],
        [{"role": "user", "content": "hi"}],
        time.time() + 5,
    )
    assert won is not None and won[1] == "ollama-cloud"
    time.sleep(0.5)  # let the losing pin finish and record its own slug
    assert master_ai._lane_model_name("ollama-cloud") == "nemotron-3-super"


def test_notice_names_provider_and_model(capsys):
    master_ai._LANE_SLUGS.clear()
    master_ai._LANE_SLUGS["nvidia"] = "nvidia/llama-3.3-nemotron-super-49b-v1.5"
    master_ai._notice_backup_answered("opencode-go::grok-4.7", "nvidia")
    out = capsys.readouterr().out
    assert "nvidia · nvidia/llama-3.3-nemotron-super-49b-v1.5" in out
    assert master_ai._BACKUP_ANSWERED == "nvidia/llama-3.3-nemotron-super-49b-v1.5"


def test_lane_model_name_reads_model_from_lane_spelling():
    master_ai._LANE_SLUGS.clear()
    assert master_ai._lane_model_name("ollama::gpt-oss:120b") == "gpt-oss:120b"
    assert (
        master_ai._lane_model_name("qwen/qwen3-coder:free") == "qwen/qwen3-coder:free"
    )
    assert master_ai._lane_model_name("nvidia") == ""  # never a guess
