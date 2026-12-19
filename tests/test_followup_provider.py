"""The follow-up answer pass must not fall onto groq for models without their own provider."""

import stt_server


def test_mimo_models_use_default_lane_not_groq():
    assert stt_server._cloud_followup_provider("mimo-pro") == "opencode"
    assert stt_server._cloud_followup_provider("") == "opencode"


def test_named_provider_models_keep_their_provider():
    assert stt_server._cloud_followup_provider("cerebras") == "cerebras"
