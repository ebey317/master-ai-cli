import chat_history as ch


def _chat(d, name, *lines):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("\n".join(lines) + "\n")


def test_search_finds_a_chat_in_the_legacy_folder_and_the_current_one(tmp_path):
    cur, old = tmp_path / "profile" / "chats", tmp_path / "legacy"
    _chat(old, "100.chat", "[2026-09-02 07:17 AM] You: audit the harness please")
    _chat(
        cur, "200.chat", "[2026-12-11 04:47 PM] You: grade this harness against hermes"
    )
    hits = ch.search(["grade", "harness"], current=cur, legacy=old)
    assert [h["path"].endswith("200.chat") for h in hits] == [True]
    both = ch.search(["harness"], current=cur, legacy=old)
    assert {h["path"].split("/")[-1] for h in both} == {"100.chat", "200.chat"}
    assert both[0]["path"].endswith("200.chat")  # newest first
    assert (
        both[0]["date"] == "2026-12-11 04:47 PM"
        and "grade this harness" in both[0]["snippet"]
    )


def test_same_file_in_both_folders_is_listed_once_and_current_wins(tmp_path):
    cur, old = tmp_path / "c", tmp_path / "o"
    _chat(cur, "5.chat", "[2026-01-01 01:00 AM] You: hello")
    _chat(old, "5.chat", "[2026-01-01 01:00 AM] You: hello")
    files = ch.all_files("*.chat", current=cur, legacy=old)
    assert len(files) == 1 and files[0].parent == cur


def test_every_word_must_appear_and_missing_folders_are_fine(tmp_path):
    cur = tmp_path / "c"
    _chat(cur, "1.chat", "[2026-01-01 01:00 AM] You: only apples here")
    assert ch.search(["apples", "pears"], current=cur, legacy=tmp_path / "nope") == []
    assert ch.search([], current=cur) == []


def test_the_model_is_told_every_folder_and_given_a_working_search_command(tmp_path):
    cur = tmp_path / "chats"
    cur.mkdir()
    text = ch.where_text(current=cur)
    assert str(cur) in text and "chat_history.py" in text and "USER'S words" in text


def test_the_users_word_finds_a_chat_that_used_a_synonym(tmp_path):
    # Regression 2026-12-11: user said "grade", the saved chat said "rate".
    cur = tmp_path / "c"
    _chat(
        cur,
        "7.chat",
        "[2026-12-11 02:38 PM] You: if you were to rate this framework and compare it to other agent harnesses",
        "[2026-12-11 02:38 PM] AI: It offers tighter local integration than generic harnesses.",
    )
    assert ch.search(["grade", "harness"], current=cur, legacy=tmp_path / "x")
    assert not ch.search(["grade", "kubernetes"], current=cur, legacy=tmp_path / "x")


def test_exchange_returns_the_question_and_the_answer_without_noise(tmp_path):
    cur = tmp_path / "c"
    _chat(
        cur,
        "8.chat",
        "[2026-12-11 02:38 PM] You: rate this framework against hermes",
        "[Current task list — 5/5 done]",
        "All tasks done.",
        "[2026-12-11 02:38 PM] AI: It is stronger on local control.",
        "[2026-12-11 02:39 PM] You: unrelated follow up",
    )
    text = ch.exchange(cur / "8.chat", ["grade", "hermes"])
    assert "rate this framework" in text and "stronger on local control" in text
    assert "unrelated follow up" not in text and "Current task list" not in text


def test_newest_activity_comes_first_and_automated_test_chats_are_skipped(tmp_path):
    import os

    cur = tmp_path / "c"
    _chat(cur, "100.chat", "[2026-01-01 01:00 AM] You: rate the harness")
    _chat(cur, "200.chat", "[2026-02-01 01:00 AM] You: rate the harness")
    _chat(cur, "pupil_smoke.chat", "[2026-03-01 01:00 AM] You: rate the harness")
    os.utime(cur / "100.chat", (1_000, 1_000))
    os.utime(cur / "200.chat", (2_000, 2_000))
    os.utime(cur / "pupil_smoke.chat", (3_000, 3_000))
    hits = ch.search(["grade", "harness"], current=cur, legacy=tmp_path / "x")
    assert [h["path"].split("/")[-1] for h in hits] == ["200.chat", "100.chat"]


def test_the_users_own_question_beats_chats_that_only_mention_the_words(tmp_path):
    cur = tmp_path / "c"
    _chat(
        cur, "100.chat", "[2026-12-11 02:38 PM] You: rate this framework against hermes"
    )
    _chat(
        cur,
        "300.chat",
        "[2026-12-11 04:47 PM] You: do you remember me asking you to grade the framework? check the previous chats",
        "[2026-12-11 04:47 PM] AI: searching for grade and framework in old chats",
    )
    hits = ch.search(["grade", "framework"], current=cur, legacy=tmp_path / "x")
    assert hits[0]["path"].endswith("100.chat") and hits[0]["snippet"]


def test_the_session_being_asked_from_is_skipped(tmp_path):
    cur = tmp_path / "c"
    _chat(cur, "100.chat", "[2026-12-11 02:38 PM] You: rate the harness")
    _chat(cur, "300.chat", "[2026-12-11 04:47 PM] You: rate the harness again")
    hits = ch.search(
        ["grade", "harness"], current=cur, legacy=tmp_path / "x", skip=["300"]
    )
    assert [h["path"].split("/")[-1] for h in hits] == ["100.chat"]
