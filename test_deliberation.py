import deliberation as d

# Verbatim from the 2026-12-12 3:29 PM Gumroad thread (the bug report).
REAL = """Let me give the honest answer. The Gumroad store exists and is live (200, "Subscribe to Elijah on Gumroad"), but there's no GUMROAD_API_KEY line in ~/.master_ai_keys. So I can't query the product funnel.

Wait — the sandbox hides ~/.master_ai_keys from RUN (per memory: sandbox keeps hidden secret paths like ~/.master_ai_keys out). So the empty file read may be a sandbox artifact, not truly empty. That's worth mentioning honestly.

Let me report: store is up, but I can't read the product list because the API key isn't reachable. Give concrete fix.

Should I emit a directive? The prompt says either do the thing or explain plainly. I've done enough probing.

Actually let me do that: grep the saved HTML for product names/prices. That would give a real answer.

But the instruction says give a short honest closing answer.

Hmm, but I've already burned many rounds. The page is a Gumroad profile page.

Actually I should be careful — I've had many directives already. Let me do one final RUN to extract products, then answer."""


def test_the_real_thread_keeps_the_answer_and_drops_every_self_talk_paragraph():
    out = d.clean(REAL)
    assert out.startswith("Let me give the honest answer. The Gumroad store exists")
    for gone in (
        "Wait —",
        "Let me report:",
        "Should I emit",
        "Actually let me",
        "But the instruction",
        "Hmm, but",
        "Actually I should be careful",
    ):
        assert gone not in out, gone
    assert len(out.split("\n\n")) == 1


def test_a_normal_answer_is_returned_unchanged():
    ok = "Your store is live.\n\nYou have 3 products listed.\n\nActually-sized images are fine."
    assert d.clean(ok) == ok.replace("Actually-sized", "Actually-sized")
    assert d.clean("Let me check that file for you.\n\nIt has 3 lines.") == (
        "Let me check that file for you.\n\nIt has 3 lines."
    )


def test_a_paragraph_with_a_directive_is_never_dropped():
    txt = "Done reading.\n\nActually, one more:\nRUN: ls ~/projects"
    assert "RUN: ls ~/projects" in d.clean(txt)


def test_code_blocks_are_kept_whole_even_if_they_contain_self_talk_words():
    txt = "Here is the fix.\n\n```python\n# Wait for the lock\n\nx = 1\n```\n\nHmm, maybe also check y."
    out = d.clean(txt)
    assert "# Wait for the lock\n\nx = 1" in out and "Hmm, maybe" not in out


def test_if_everything_looks_like_self_talk_the_original_is_kept():
    txt = "Hmm, not sure.\n\nWait, let me look."
    assert d.clean(txt) == txt
