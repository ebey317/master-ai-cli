"""Only a real 'look at my screen' request captures the desktop."""

import master_ai


def test_short_screen_requests_still_capture():
    for t in (
        "look at my screen",
        "what's on my screen?",
        "take a screenshot",
        "Take a screenshot and tell me what's wrong",
    ):
        assert master_ai._wants_screen_look(t), t


def test_task_that_mentions_a_screenshot_step_does_not_capture():
    live = (
        "Yes, pick it back up and finish the sidebar date groups with search and the "
        "composer polish (Dec 18 WEB APP LOOK items 5 and 6). Work only in "
        "~/master-ai-webui-test, take a screenshot of http://100.101.249.96:18143 when "
        "done, and write READY with the evidence in ~/MD/HANDOFF.md."
    )
    assert not master_ai._wants_screen_look(live)
    assert not master_ai._wants_screen_look("take a screenshot of example.com/pricing")
