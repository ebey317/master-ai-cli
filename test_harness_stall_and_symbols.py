"""Two faults seen live on 2026-12-16 while Sensei was given a review task."""

import pytest

import dispatch
import master_ai


@pytest.mark.parametrize(
    "narrative",
    [
        "Now I have both diffs fully. Appending the read-only review findings to "
        "HANDOFF.md. Appending findings to HANDOFF.md now.",
        "Preparing the read-only review — fetching the full diffs now.\n"
        "Reviewing 5870ac3 and af03d6a now — pulling both diffs and compiling the section.",
    ],
)
def test_gerund_announcement_is_a_stall(narrative):
    assert dispatch._announces_without_acting(narrative)


@pytest.mark.parametrize(
    "narrative",
    [
        "Everything is working now.",
        "Nothing is failing now.",
        "Logging is enabled now.",
        "Appending worked and the file is saved now.",
        "Should I start appending the findings now?",
        "The review found two bugs.",
    ],
)
def test_real_answers_are_not_stalls(narrative):
    assert not dispatch._announces_without_acting(narrative)


def test_capitalized_words_are_not_code_symbols():
    text = "Task from Claude at Lijah's direction. Sensei, append to HANDOFF.md. Read the Commits."
    found = master_ai._extract_target_symbols(text, ignored_symbols={"handoff"})
    assert not {"Task", "Claude", "Lijah", "Sensei", "Read", "Commits"} & set(found)


def test_real_code_symbols_are_still_found():
    text = "explain HelpNowCore, CLOUD_SYSTEM, process_reply and class Config"
    found = master_ai._extract_target_symbols(text)
    assert {"HelpNowCore", "CLOUD_SYSTEM", "process_reply", "Config"} <= set(found)
