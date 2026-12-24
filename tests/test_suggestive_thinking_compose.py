"""The compose seam in the loop (2026-12-24).

The loop already decided *whether* to speak. These tests hold the new step:
what gets said is the composed line when there is one, and the detector's
headline when there is not.
"""

from __future__ import annotations

import suggestive_thinking as st


def _candidate(**over):
    base = {
        "source": "grant-deadlines",
        "headline": "grant closes in 9 days",
        "detail": "Community Growth Grant, no background requirement",
        "novelty": 0.9,
        "actionable": 0.9,
        "timely": 0.9,
        "interruption_worthy": 0.9,
        "outcome": 0.9,
        "question": "Want me to pull the answers from your intake form?",
        "deliverable": "a filled application draft",
        "action_type": "grant_packet",
    }
    base.update(over)
    return st.Candidate(**base)


def test_the_composed_line_is_what_gets_delivered():
    delivered = []
    seen = []

    def composer(candidate):
        seen.append(candidate.headline)
        return "This grant pays and does not ask about your background."

    st.run_loop(
        gather=lambda: [_candidate()],
        deliver=delivered.append,
        compose_text=composer,
    )
    assert seen == ["grant closes in 9 days"]
    assert delivered and delivered[0].headline == (
        "This grant pays and does not ask about your background."
    )
    # the rest of the candidate travels with it
    assert delivered[0].action_type == "grant_packet"
    assert delivered[0].question.startswith("Want me to")


def test_without_a_composer_nothing_changes():
    delivered = []
    st.run_loop(gather=lambda: [_candidate()], deliver=delivered.append)
    assert delivered[0].headline == "grant closes in 9 days"


def test_a_composer_that_declines_falls_back_to_the_headline():
    delivered = []
    st.run_loop(
        gather=lambda: [_candidate()],
        deliver=delivered.append,
        compose_text=lambda c: None,
    )
    assert delivered[0].headline == "grant closes in 9 days"


def test_a_broken_composer_never_swallows_a_nudge():
    delivered = []

    def boom(candidate):
        raise RuntimeError("model lane down")

    st.run_loop(
        gather=lambda: [_candidate()], deliver=delivered.append, compose_text=boom
    )
    assert delivered[0].headline == "grant closes in 9 days"


def test_the_composer_only_sees_what_passed_the_filter():
    seen = []
    quiet = _candidate(
        source="email-count",
        headline="3 unread",
        novelty=0.0,
        actionable=0.0,
        timely=0.0,
        interruption_worthy=0.0,
        outcome=0.0,
    )
    st.run_loop(
        gather=lambda: [quiet],
        deliver=lambda c: None,
        compose_text=lambda c: seen.append(c.headline) or "should not happen",
    )
    assert seen == []
