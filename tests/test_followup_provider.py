"""The follow-up answer pass must not fall onto groq for models without their own provider."""

import stt_server


def test_answer_pass_uses_the_users_own_model_not_groq_or_the_free_lane():
    assert stt_server._cloud_followup_provider("mimo-pro") == "mimo-pro"
    assert stt_server._cloud_followup_provider("") == "opencode"


def test_free_capped_lane_is_asked_last():
    lanes = stt_server._answer_lanes("mimo-pro")
    assert lanes[0] == "mimo-pro" and lanes[-1] == "opencode"
    assert len(lanes) == len(set(lanes))


def test_named_provider_models_keep_their_provider():
    assert stt_server._cloud_followup_provider("cerebras") == "cerebras"


def test_search_results_keep_enough_text_for_an_answer():
    long_text = "Price line. " * 100  # 1200 chars
    block = stt_server._format_server_action_results(
        [
            {
                "kind": "SEARCH",
                "target": "diesel heater",
                "status": "success",
                "executed": True,
                "observed_text": long_text,
            }
        ]
    )
    assert long_text[:900] in block


class _OnlyNamedLaneAnswers:
    """The default lane gives nothing; a named lane answers."""

    def __init__(self):
        self.providers = []

    def ask_cloud(self, messages, provider="opencode"):
        self.providers.append(provider)
        return (
            "A $150 heater plus a 460Wh battery fits under $300."
            if provider == "mimo-flash"
            else ""
        )


def test_empty_default_lane_falls_to_a_named_lane():
    cloud = _OnlyNamedLaneAnswers()
    history = [
        {"role": "user", "content": "diesel heater and battery under $300"},
        {"role": "assistant", "content": "SEARCH: x"},
    ]
    out = stt_server._synthesize_server_followup(
        cloud,
        history,
        reply_with_results="SEARCH: x\n\nraw dump",
        server_results_block="[PREVIOUS ROUND RESULTS] a result",
        provider="opencode",
    )
    assert out.startswith("A $150 heater")
    assert cloud.providers[0] == "opencode" and cloud.providers[-1] == "mimo-flash"


class _SearchThenAnswer:
    """Model answers the first pass with another SEARCH line, then really answers."""

    def __init__(self):
        self.calls = 0

    def ask_cloud(self, messages, provider="opencode"):
        self.calls += 1
        if self.calls == 1:
            return "Let me check one more price.\nSEARCH: 12V 50Ah LiFePO4 price"
        return "Heater about $120 plus a 50Ah LiFePO4 about $130 comes to roughly $250."

    def web_search(self, q):
        return "1. Eco-Worthy 12V 50Ah LiFePO4 - $129"


def test_extra_search_lines_are_run_and_the_user_gets_an_answer():
    cloud = _SearchThenAnswer()
    history = [
        {"role": "user", "content": "heater and battery under $300"},
        {"role": "assistant", "content": "SEARCH: x"},
    ]
    out = stt_server._synthesize_server_followup(
        cloud,
        history,
        reply_with_results="SEARCH: x\n\nraw",
        server_results_block="[PREVIOUS ROUND RESULTS] r",
        provider="opencode",
    )
    assert "SEARCH:" not in out
    assert "$250" in out
    assert cloud.calls == 2


def test_saved_ui_mode_reads_the_toggle_file(tmp_path):
    f = tmp_path / "mode"
    f.write_text("auto\n")
    assert stt_server._saved_ui_mode(str(f)) == "auto"
    f.write_text("nonsense")
    assert stt_server._saved_ui_mode(str(f)) == ""
    assert stt_server._saved_ui_mode(str(tmp_path / "missing")) == ""


def test_answer_pass_sees_a_whole_repo_listing_not_just_the_first_line():
    # 17 repos at ~60 chars each (~1000 chars) -- the live listing that the
    # answer pass used to see only the first 240 characters of.
    listing = "\n".join(
        f"repo-{i:02d} | Python | 2026-12-{i:02d} | public" for i in range(1, 18)
    )
    block = stt_server._format_server_action_results(
        [
            {
                "kind": "RUN",
                "target": "gh repo list",
                "status": "success",
                "executed": True,
                "observed_text": listing,
            }
        ]
    )
    assert "repo-01" in block and "repo-17" in block


def test_one_huge_result_is_clipped_with_a_note_and_others_still_fit():
    huge = "x" * 50000
    block = stt_server._format_server_action_results(
        [
            {
                "kind": "RUN",
                "target": "cat big.log",
                "status": "success",
                "executed": True,
                "observed_text": huge,
            },
            {
                "kind": "RUN",
                "target": "echo tail",
                "status": "success",
                "executed": True,
                "observed_text": "SECOND-RESULT-VISIBLE",
            },
        ]
    )
    assert "more characters not shown" in block
    assert "SECOND-RESULT-VISIBLE" in block
    assert len(block) < 15000


class _BackupAnswersWithOnlyARun:
    """Live 2026-12-19: the first two lanes answered the answer pass with a lone RUN."""

    def __init__(self):
        self.providers = []

    def ask_cloud(self, messages, provider="opencode"):
        self.providers.append(provider)
        if provider in ("opencode", "mimo-flash"):
            return (
                "RUN: gh repo list ebey317 --limit 100 2>&1 || curl -s "
                "https://api.github.com/users/ebey317/repos?per_page=100"
            )
        return "You have 17 public repos; the newest is browser-agent.\n\nDONE: listed repos"


def test_command_only_answer_is_skipped_for_a_lane_that_answers_in_words():
    cloud = _BackupAnswersWithOnlyARun()
    out = stt_server._synthesize_server_followup(
        cloud,
        [{"role": "user", "content": "check my repositories on github."}],
        reply_with_results="RUN: curl ...\n\nraw listing",
        server_results_block="[PREVIOUS ROUND RESULTS] browser-agent ...",
        provider="opencode",
    )
    assert out.startswith("You have 17 public repos")
    assert "RUN:" not in out
    assert "mimo-pro" in cloud.providers


class _CountsWhenCutOff:
    """Answer pass asks for a count, gets it, then answers exactly."""

    def __init__(self):
        self.calls, self.ran = 0, []

    def ask_cloud(self, messages, provider="opencode"):
        self.calls += 1
        if self.calls == 1:
            return "RUN: gh repo list ebey317 --limit 200 | wc -l"
        assert "$ gh repo list ebey317 --limit 200 | wc -l" in messages[-1]["content"]
        return "You have exactly 61 repos on GitHub.\n\nDONE: counted"

    def confirm_run(self, cmd):
        self.ran.append(cmd)
        return type("R", (), {"stdout": "61\n", "stderr": ""})()


def test_cut_off_result_gets_an_exact_answer_by_running_one_check():
    cloud = _CountsWhenCutOff()
    out = stt_server._synthesize_server_followup(
        cloud,
        [{"role": "user", "content": "how many repos do I have on github?"}],
        reply_with_results="RUN: gh repo list\n\nraw listing",
        server_results_block="[PREVIOUS ROUND RESULTS] ... [... 9000 more characters not shown]",
        provider="opencode",
    )
    assert cloud.ran == ["gh repo list ebey317 --limit 200 | wc -l"]
    assert out.startswith("You have exactly 61 repos")
    assert "RUN:" not in out


class _RefusedCheckStillAnswers:
    def __init__(self):
        self.calls = 0

    def ask_cloud(self, messages, provider="opencode"):
        self.calls += 1
        if self.calls <= 3:
            return "RUN: rm -rf ~/x"
        return "I could not check that safely; the listing shows at least 17 repos."

    def confirm_run(self, cmd):
        return None  # refused by the safety gates


def test_refused_check_never_leaves_the_user_with_an_empty_turn():
    out = stt_server._synthesize_server_followup(
        _RefusedCheckStillAnswers(),
        [{"role": "user", "content": "how many repos?"}],
        reply_with_results="x",
        server_results_block="[PREVIOUS ROUND RESULTS] a",
        provider="opencode",
    )
    assert out.startswith("I could not check that safely")


def test_done_bookkeeping_line_is_hidden_from_the_reader():
    live = (
        "You're signed into GitHub as **ebey317** with **16 public repos**.\n\n"
        "DONE: GitHub account ebey317 confirmed with 16 public repos."
    )
    assert stt_server._hide_done_lines(live) == (
        "You're signed into GitHub as **ebey317** with **16 public repos**."
    )


def test_reply_that_is_only_a_done_line_keeps_its_summary():
    assert (
        stt_server._hide_done_lines("DONE: Listed all 17 repos.")
        == "Listed all 17 repos."
    )
    assert stt_server._hide_done_lines("No done line here.") == "No done line here."
