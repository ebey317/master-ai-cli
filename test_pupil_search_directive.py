"""Pupil's server runs SEARCH: lines instead of showing them as the answer.

2026-12-13 live: "What's the weather tomorrow in Indianapolis?" -> Pupil's
whole reply was "SEARCH: Indianapolis weather forecast tomorrow"; SEARCH is
not a typed action, so the server never ran it.
"""

import stt_server


class FakeAgent:
    def __init__(self, fail=False):
        self.queries, self.fail = [], fail

    def web_search(self, q):
        self.queries.append(q)
        if self.fail:
            raise TimeoutError("all engines down")
        return f"results for {q}"


def test_search_line_runs_and_returns_results():
    m = FakeAgent()
    out = stt_server._run_search_directives(
        m,
        "SEARCH: Indianapolis weather forecast tomorrow\n\nGetting the live forecast.",
    )
    assert out == [
        (
            "Indianapolis weather forecast tomorrow",
            "results for Indianapolis weather forecast tomorrow",
        )
    ]


def test_bold_markdown_form_and_duplicates():
    m = FakeAgent()
    out = stt_server._run_search_directives(
        m, "**SEARCH:** ohio news\nSEARCH: ohio news\n"
    )
    assert m.queries == ["ohio news"]
    assert len(out) == 1


def test_capped_per_turn():
    m = FakeAgent()
    reply = "\n".join(f"SEARCH: topic {i}" for i in range(6))
    assert len(stt_server._run_search_directives(m, reply)) == 3


def test_search_inside_a_sentence_is_not_a_directive():
    m = FakeAgent()
    assert (
        stt_server._run_search_directives(m, "I could SEARCH: the web, but no.") == []
    )
    assert m.queries == []


def test_dead_search_reports_instead_of_raising():
    out = stt_server._run_search_directives(FakeAgent(fail=True), "SEARCH: x")
    assert out[0][0] == "x" and "Search unavailable" in out[0][1]


def test_two_searches_glued_on_one_line_are_split():
    m = FakeAgent()
    stt_server._run_search_directives(
        m, "SEARCH: weather Indianapolis IndianaSEARCH: weather Indy"
    )
    assert m.queries == ["weather Indianapolis Indiana", "weather Indy"]
