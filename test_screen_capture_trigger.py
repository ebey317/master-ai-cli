"""Only a request about the USER'S screen may capture the desktop.
2026-12-16: "read-only: the first-run welcome screen of the new app" took a
screenshot of Lijah's desktop and sent it to a cloud vision model."""

import pytest

import master_ai

SHOULD_CAPTURE = [
    "look at my screen",
    "can you look at my screen and tell me what's wrong",
    "what's on my screen?",
    "what is on the screen",
    "see my desktop",
    "describe my whole screen",
    "check my screen",
    "take a screenshot",
    "read this screenshot",
]
MUST_NOT_CAPTURE = [
    "Next, read-only: the first-run welcome screen of the new app (static/ onboarding files) tells a new user what to do.",
    "check the login screen of the app",
    "read the onboarding screen code in static/onboarding.js",
    "see the screen in the docs",
    "the splash screen looks off in the CSS",
    "look at the settings screen component",
]


@pytest.mark.parametrize("text", SHOULD_CAPTURE)
def test_user_screen_requests_capture(text):
    assert master_ai._LOOK_AT_SCREEN_RE.search(text)


@pytest.mark.parametrize("text", MUST_NOT_CAPTURE)
def test_app_screen_mentions_do_not_capture(text):
    assert not master_ai._LOOK_AT_SCREEN_RE.search(text)
