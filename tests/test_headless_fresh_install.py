"""Fresh-install headless runs: right default model, honest status.

Regression (2026-12-19 clean-machine install test): with no pinned model the
router fell back to the small local model, which answered the buyer's first
task ("count the lines in words.txt") with RUNTERM "..." lines that never
ran, and the JSON still said "status": "success". Oracle: the buyer-facing
contract in README ("add a model key ... then run --headless") -- a buyer
with a cloud key gets the cloud lanes, and a run that did nothing must not
claim success.
"""

import json
import sys
import types

import headless_runner as hr


def _fake_master_ai(monkeypatch, *, keys, pinned=None):
    seen = {}
    fake = types.SimpleNamespace(
        KEYS=keys,
        PINNED_MODEL=pinned,
        CLOUD_MODEL_NAMES=frozenset({"opencode-go", "openrouter"}),
        _load_fallback_order=lambda: ["ollama-cloud", "opencode-go", "openrouter"],
    )

    def router(messages, model=None):
        seen["model"] = model
        return "All done.", 0.1

    fake.ask_model_router = router
    monkeypatch.setitem(sys.modules, "master_ai", fake)
    return seen


def _run(tmp_path, monkeypatch, **runner_kw):
    monkeypatch.chdir(tmp_path)
    r = hr.HeadlessRunner(task="say hi", max_turns=1, json_output=True, **runner_kw)
    return json.loads(r.run())


def test_with_a_cloud_key_and_no_pin_the_cloud_chain_is_used(tmp_path, monkeypatch):
    seen = _fake_master_ai(monkeypatch, keys={"openrouter": "x" * 40})
    _run(tmp_path, monkeypatch)
    # first chain lane the router can actually route (ollama-cloud is skipped)
    assert seen["model"] == "opencode-go"


def test_without_any_cloud_key_the_local_default_stays(tmp_path, monkeypatch):
    seen = _fake_master_ai(monkeypatch, keys={})
    _run(tmp_path, monkeypatch)
    assert seen["model"] is None


def test_a_pinned_model_or_explicit_model_wins(tmp_path, monkeypatch):
    seen = _fake_master_ai(
        monkeypatch, keys={"openrouter": "x" * 40}, pinned="mimo-pro"
    )
    _run(tmp_path, monkeypatch)
    assert seen["model"] is None  # router applies the pin itself
    seen = _fake_master_ai(monkeypatch, keys={"openrouter": "x" * 40})
    _run(tmp_path, monkeypatch, model="mimo::mimo-v2.6-flash")
    assert seen["model"] == "mimo::mimo-v2.6-flash"


def test_unrunnable_tool_commands_are_an_error_not_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = hr.HeadlessRunner(task="count lines", max_turns=5, json_output=True)
    # the exact reply the small local model gave on the buyer machine
    r._model_reply = lambda h: (
        'READ words.txt\nCREATE count.txt\nRUNTERM "wc -l words.txt > count.txt"'
    )
    out = json.loads(r.run())
    assert out["status"] == "error"
    assert "could not run" in out["result"]
    assert not (tmp_path / "count.txt").exists()


def test_plain_answers_with_no_tools_are_still_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = hr.HeadlessRunner(task="say hi", max_turns=3, json_output=True)
    r._model_reply = lambda h: "Hello! Nothing to run for this one.\nCOMPLETE"
    assert json.loads(r.run())["status"] == "success"


def test_cli_exit_code_is_nonzero_when_nothing_could_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        hr.HeadlessRunner, "_model_reply", lambda self, h: 'RUNTERM "ls"'
    )
    assert hr.main(["--headless", "--task", "list files", "--json"]) == 1


def test_json_mode_stdout_is_only_the_json_document(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def chatty(self, h):
        print("      →   answering with backup: nemotron")  # lane notice
        return "Done.\nCOMPLETE"

    monkeypatch.setattr(hr.HeadlessRunner, "_model_reply", chatty)
    hr.main(["--headless", "--task", "x", "--json"])
    out, err = capsys.readouterr()
    assert json.loads(out)["status"] == "success"
    assert "answering with backup" in err
