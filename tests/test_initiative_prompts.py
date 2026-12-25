"""The composer that turns a candidate into one sourced nudge.

2026-12-24: the detectors produced status lines; compose() is the part that
writes an idea, and these tests hold it to the rules in the skill.
"""

from __future__ import annotations

import json

import initiative_prompts as ip

EVIDENCE = (
    "grant-index.md: Community Growth Grant closes 2027-01-02; no background "
    "or degree requirement. profile.md: Lijah has 4 years self-taught, no degree."
)


def _answer(**over):
    base = {
        "text": "The Community Growth Grant pays and it does not ask about your "
        "background. It closes 2027-01-02.",
        "why": [
            "Community Growth Grant has no background or degree requirement",
            "it closes 2027-01-02",
        ],
        "step": "Pull the two answers it needs from your intake form.",
        "source_id": "grant-index",
    }
    base.update(over)
    return json.dumps(base)


def test_a_good_answer_becomes_the_nudge():
    out = ip.compose(
        "grant closing soon", "grant-deadlines", EVIDENCE, lambda s, u: _answer()
    )
    assert out is not None
    assert out["text"].startswith("The Community Growth Grant pays")
    assert out["lane"] == "money"
    assert out["step"].startswith("Pull the two answers")


def test_it_never_asks_without_evidence():
    called = []
    out = ip.compose(
        "grant closing", "grant-deadlines", "   ", lambda s, u: called.append(1)
    )
    assert out is None
    assert called == []


def test_an_invented_amount_is_refused():
    bad = _answer(text="The grant pays $5,000 and asks nothing about background.")
    assert ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: bad) is None


def test_an_invented_date_is_refused():
    bad = _answer(text="The grant closes 12/31 and asks nothing about background.")
    assert ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: bad) is None


def test_a_fact_that_is_not_in_the_evidence_is_refused():
    bad = _answer(why=["the reviewing committee meets weekly", "it closes 2027-01-02"])
    assert ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: bad) is None


def test_pressure_phrasing_is_refused():
    bad = _answer(text="You should apply today, it closes 2027-01-02.")
    assert ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: bad) is None


def test_long_answers_are_refused():
    long_text = (
        "The Community Growth Grant pays. It does not ask about background. "
        "It closes 2027-01-02. Apply now. Do it today."
    )
    assert (
        ip.compose(
            "grant", "grant-deadlines", EVIDENCE, lambda s, u: _answer(text=long_text)
        )
        is None
    )


def test_silence_is_respected():
    assert (
        ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: _answer(text=""))
        is None
    )


def test_a_fenced_json_answer_still_parses():
    fenced = "```json\n" + _answer() + "\n```"
    assert (
        ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: fenced)
        is not None
    )


def test_a_model_that_raises_falls_back_quietly():
    def boom(system, user):
        raise RuntimeError("no lane")

    assert ip.compose("grant", "grant-deadlines", EVIDENCE, boom) is None


def test_garbage_answer_falls_back_quietly():
    # Plain text with an invented amount should still be rejected.
    assert (
        ip.compose("grant", "grant-deadlines", EVIDENCE, lambda s, u: "pays $5,000")
        is None
    )


def test_plain_text_without_json_still_works():
    # Models often ignore the JSON instruction. If the plain text survives
    # validation (no invented figures, no banned phrases, under length),
    # we accept it rather than silently returning None.
    out = ip.compose(
        "grant closing",
        "grant-deadlines",
        EVIDENCE,
        lambda s, u: (
            "The Community Growth Grant pays and it does not ask about your background."
        ),
    )
    assert out is not None
    assert "Community Growth Grant" in out["text"]
    assert out["step"] == ""  # no step field in plain text fallback


def test_the_prompt_carries_the_lane_and_the_rules():
    system, user = ip.build_prompt("grant closing", "grant-deadlines", EVIDENCE)
    assert "money" in user
    assert "grant-index.md" in user
    assert "Never invent a date" in system
    assert "no guilt about idle time" in system


def test_each_source_maps_to_its_own_lane():
    assert ip.lane_for("grant-deadlines") == "money"
    assert ip.lane_for("school-aid-mail") == "school"
    assert ip.lane_for("sensei-chat-stale") == "people"
    assert ip.lane_for("stale-project") == "built"
    assert ip.lane_for("something-else") == "mind"


def test_an_explicit_lane_marker_beats_the_keywords():
    # A mail candidate carries its lane in the source id, because "mail" on its
    # own says nothing about which prompt to use.
    assert ip.lane_for("mail-content:school:104") == "school"
    assert ip.lane_for("mail-content:life:12") == "life"
    assert ip.lane_for("mail-content:money:7") == "money"


def test_default_ask_returns_router_text(monkeypatch):
    fake = type(
        "FakeMasterAI",
        (),
        {
            "ask_model_router": lambda self, messages, max_tokens: (
                "composed nudge",
                1.2,
            )
        },
    )()
    monkeypatch.setitem(__import__("sys").modules, "master_ai", fake)
    assert ip.default_ask("system", "user") == "composed nudge"


def test_default_ask_returns_none_when_router_raises(monkeypatch):
    class FakeMasterAI:
        def ask_model_router(self, messages, max_tokens):
            raise RuntimeError("no lane")

    monkeypatch.setitem(__import__("sys").modules, "master_ai", FakeMasterAI())
    assert ip.default_ask("system", "user") is None


def test_default_ask_returns_none_when_import_fails(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "master_ai", None)
    assert ip.default_ask("system", "user") is None
