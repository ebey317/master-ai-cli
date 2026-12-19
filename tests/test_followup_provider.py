"""The follow-up answer pass must not fall onto groq for models without their own provider."""

import stt_server


def test_mimo_models_use_default_lane_not_groq():
    assert stt_server._cloud_followup_provider("mimo-pro") == "opencode"
    assert stt_server._cloud_followup_provider("") == "opencode"


def test_named_provider_models_keep_their_provider():
    assert stt_server._cloud_followup_provider("cerebras") == "cerebras"


def test_search_results_keep_enough_text_for_an_answer():
    long_text = "Price line. " * 100  # 1200 chars
    block = stt_server._format_server_action_results(
        [
            {
                "kind": "SEARCH",
                "target": "diesel heater",
                "status": "success",
                "executed": True,
                "observed_text": long_text,
            }
        ]
    )
    assert long_text[:900] in block


class _PinnedCapCloud:
    """Answers nothing while a pinned model is set (it is capped); answers once the pin is cleared."""

    PINNED_MODEL = "mimo-pro"

    def __init__(self):
        self.sizes = []

    def ask_cloud(self, messages, provider="opencode"):
        self.sizes.append(len(messages))
        if self.PINNED_MODEL:
            return ""
        return "A $150 heater plus a 460Wh battery fits under $300."


def test_empty_answer_is_retried_with_the_pin_cleared_and_pin_restored():
    cloud = _PinnedCapCloud()
    history = [
        {"role": "user", "content": "diesel heater and battery under $300"},
        {"role": "assistant", "content": "SEARCH: x"},
    ]
    out = stt_server._synthesize_server_followup(
        cloud,
        history,
        reply_with_results="SEARCH: x\n\nraw dump",
        server_results_block="[PREVIOUS ROUND RESULTS] a result",
        provider="opencode",
    )
    assert out.startswith("A $150 heater")
    assert cloud.sizes == [
        2,
        2,
    ]  # short question+results prompt both times, not the whole history
    assert cloud.PINNED_MODEL == "mimo-pro"


class _SearchThenAnswer:
    """Model answers the first pass with another SEARCH line, then really answers."""

    def __init__(self):
        self.calls = 0

    def ask_cloud(self, messages, provider="opencode"):
        self.calls += 1
        if self.calls == 1:
            return "Let me check one more price.\nSEARCH: 12V 50Ah LiFePO4 price"
        return "Heater about $120 plus a 50Ah LiFePO4 about $130 comes to roughly $250."

    def web_search(self, q):
        return "1. Eco-Worthy 12V 50Ah LiFePO4 - $129"


def test_extra_search_lines_are_run_and_the_user_gets_an_answer():
    cloud = _SearchThenAnswer()
    history = [
        {"role": "user", "content": "heater and battery under $300"},
        {"role": "assistant", "content": "SEARCH: x"},
    ]
    out = stt_server._synthesize_server_followup(
        cloud,
        history,
        reply_with_results="SEARCH: x\n\nraw",
        server_results_block="[PREVIOUS ROUND RESULTS] r",
        provider="opencode",
    )
    assert "SEARCH:" not in out
    assert "$250" in out
    assert cloud.calls == 2


def test_saved_ui_mode_reads_the_toggle_file(tmp_path):
    f = tmp_path / "mode"
    f.write_text("auto\n")
    assert stt_server._saved_ui_mode(str(f)) == "auto"
    f.write_text("nonsense")
    assert stt_server._saved_ui_mode(str(f)) == ""
    assert stt_server._saved_ui_mode(str(tmp_path / "missing")) == ""
