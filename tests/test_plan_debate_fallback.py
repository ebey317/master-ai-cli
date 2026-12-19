"""A failed plan debate must still produce a plan from the pinned model."""

import master_ai
import sensei_reasoning_loop as rl


def _fake_chat(monkeypatch, pinned_reply, revision_fails=True):
    calls = []

    def fake_chat(model, system, user, timeout=600, num_predict=2000, **kwargs):
        calls.append(model)
        if model == "pinned-model":
            return pinned_reply, 0.1
        if model in ("dead-a", "dead-b"):
            return "", 0.1
        if model in ("seed-a", "seed-b"):
            return f"PLAN {model}", 0.1
        if model == "merger":
            if "Merge them" in user:
                return "MERGED PLAN", 0.1
            if "Critique this plan" in user:
                return "It is fine.", 0.1
            if "Revise the plan" in user:
                if revision_fails:
                    raise RuntimeError("debate revision failed")
                return "REVISED PLAN", 0.1
        return "", 0.1

    monkeypatch.setattr(rl, "_model_chat", fake_chat)
    return calls


def test_failed_seeds_fall_back_to_pinned_model(monkeypatch):
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "pinned-model")
    calls = _fake_chat(monkeypatch, "PINNED PLAN")

    out = rl.run_plan_debate(
        "do the thing",
        planner_a="dead-a",
        planner_b="dead-b",
        max_rounds=3,
        progress=False,
    )

    assert out["plan"] == "PINNED PLAN"
    assert out["single_model_fallback"] is True
    assert out["stages"]["fallback_model"] == "pinned-model"
    assert "pinned-model" in calls


def test_failed_revision_falls_back_to_pinned_model(monkeypatch):
    monkeypatch.setattr(master_ai, "PINNED_MODEL", "pinned-model")
    calls = _fake_chat(monkeypatch, "PINNED REVISED PLAN")

    out = rl.run_plan_debate(
        "do the thing",
        planner_a="seed-a",
        planner_b="seed-b",
        merger="merger",
        max_rounds=3,
        progress=False,
    )

    assert out["plan"] == "PINNED REVISED PLAN"
    assert out["single_model_fallback"] is True
    assert out["stages"]["fallback_model"] == "pinned-model"
    assert "pinned-model" in calls
