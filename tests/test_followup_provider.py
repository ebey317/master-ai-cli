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
