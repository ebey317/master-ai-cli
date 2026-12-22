"""Model labels show what the router really picks, never a hard-coded name.

Lijah removed the "master-ai" model (API models now), so no display label
may name it. Pinned here:
1. show_tips' MODEL ROUTING row names the capability-found local model
   (routing.DEFAULT_LOCAL_MODEL), not "master-ai";
2. stt_server health's model label is hardware_model.pick_local_model();
3. _answered_model's last-resort fallback is the same pick, not a name;
4. the legacy alias "master-ai" -> DEFAULT_LOCAL_MODEL keeps working.
"""

from __future__ import annotations

import types

import pytest

import hardware_model
import master_ai
import stt_server


def test_tips_routing_row_names_the_real_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(master_ai, "DEFAULT_LOCAL_MODEL", "testmodel-7b")
    master_ai.show_tips()
    out = capsys.readouterr().out
    assert "→ testmodel-7b (one local primary brain)" in out
    assert "master-ai (one local primary brain)" not in out


def test_legacy_alias_master_ai_still_maps_to_default() -> None:
    assert (
        master_ai.MODEL_COMMAND_ALIASES.get("master-ai")
        == master_ai.DEFAULT_LOCAL_MODEL
    )
    assert master_ai.DEFAULT_LOCAL_MODEL  # a real name, not empty


def test_answered_model_fallback_is_capability_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        hardware_model, "pick_local_model", lambda log=None: "cap-found-7b"
    )
    assert stt_server._answered_model(types.SimpleNamespace()) == "cap-found-7b"
    assert stt_server._local_model_label() == "cap-found-7b"
    # An explicit lane model always beats the fallback.
    module = types.SimpleNamespace(_LAST_MODEL="lane-model-x")
    assert stt_server._answered_model(module) == "lane-model-x"


def test_health_model_label_is_capability_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        hardware_model, "pick_local_model", lambda log=None: "cap-found-7b"
    )
    with stt_server._HEALTH_CACHE_LOCK:
        stt_server._HEALTH_CACHE.clear()
    payload = stt_server._health_payload()
    assert payload["model"] == "cap-found-7b"
    assert payload["ok"] is True  # the probe may be down in a sandbox; label is not
