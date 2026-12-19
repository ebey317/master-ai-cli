"""Sensei sets up providers by itself from plain words and then answers through them.

The fake provider speaks the OpenAI-compatible shape documented by MiMo and Venice:
GET /models lists {id, type}; POST /chat/completions answers or says 402.
"""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

import provider_registry as pr

FAKE_KEY = "sk-" + "Q" * 40
PLAN_KEY = "tp-" + "P" * 49
VENICE_KEY = "V" * 32  # Venice keys carry no recognisable prefix

MODELS = {
    "data": [
        {"id": "big-chat", "type": "text"},
        {"id": "small-chat", "type": "text"},
        {"id": "pic-maker", "type": "image"},
        {"id": "clip-maker", "type": "video"},
        {"id": "voice-out", "type": "tts"},
        {"id": "voice-in", "type": "transcription"},
    ]
}


def _make_handler(mode):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.endswith("/models"):
                self._send(200, MODELS)
            else:
                self._send(404, {})

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if mode["chat"] == 402:
                self._send(402, {"error": {"message": "Insufficient account balance"}})
            else:
                self._send(
                    200,
                    {
                        "choices": [
                            {
                                "message": {"content": "hello from fake"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"total_tokens": 9},
                    },
                )

        def log_message(self, *a):
            pass

    return H


@pytest.fixture()
def fake_provider():
    mode = {"chat": 200}
    server = HTTPServer(("127.0.0.1", 0), _make_handler(mode))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", mode
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def home(tmp_path, monkeypatch, fake_provider):
    """A temp keychain (read-only, behind a symlink like the real one) and registry."""
    target = tmp_path / "master_ai_keys"
    target.write_text(
        f"MIMO_TOKENPLAN_API_KEY={PLAN_KEY}\nVENICE_API_KEY={VENICE_KEY}\n",
        encoding="utf-8",
    )
    os.chmod(target, 0o400)
    link = tmp_path / ".master_ai_keys"
    link.symlink_to(target)
    monkeypatch.setenv(pr.KEYCHAIN_ENV, str(link))
    monkeypatch.setenv(pr.REGISTRY_ENV, str(tmp_path / "providers.json"))
    base = fake_provider[0]
    for name in ("mimo", "mimo-paygo", "venice"):
        monkeypatch.setitem(pr.PROVIDER_TABLE[name], "base_url", base)
        monkeypatch.setitem(pr.PROVIDER_TABLE[name], "token_plan_base_url", base)
    return tmp_path, link, target


# --- what counts as a setup request ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "configure my MiMo key",
        "go find the key and configure it in your environment",
        "add my Venice key to the model picker",
        "set up the xiaomi token plan",
        "please register my venice provider",
    ],
)
def test_plain_setup_requests_are_recognised(text):
    assert pr.looks_like_setup_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "how do I configure my key?",
        "what is a provider key",
        "configure the thermostat",
        "my keys are on the table",
        "is the venice key set up",
        "",
    ],
)
def test_questions_and_unrelated_talk_are_left_to_the_model(text):
    assert not pr.looks_like_setup_request(text)


def test_a_bare_sk_key_is_not_assumed_to_be_mimo():
    # sk- is shared by OpenRouter, Anthropic, OpenAI and MiMo, so it proves nothing.
    assert pr.detect_provider("here: " + FAKE_KEY) is None
    assert pr.detect_provider("here: " + PLAN_KEY) == "mimo"
    assert pr.detect_provider("here: sk-or-v1-" + "a" * 40) == "openrouter"
    assert pr.detect_provider("here: xai-" + "a" * 40) is None  # xAI's, not Venice's


def test_a_pay_as_you_go_key_goes_to_the_pay_as_you_go_address():
    # MiMo docs: sk- keys use api.xiaomimimo.com; the Token Plan address answers them 401.
    assert pr._base_url_for("mimo", FAKE_KEY) == "https://api.xiaomimimo.com/v1"
    assert (
        pr._base_url_for("mimo", PLAN_KEY) == "https://token-plan-sgp.xiaomimimo.com/v1"
    )


# --- "go find the key" -----------------------------------------------------------------


def test_find_my_keys_registers_every_known_key_and_splits_model_kinds(home):
    tmp, link, target = home
    result = pr.configure_from_text("go find my keys and configure them")
    assert result["status"] == "ok"
    assert sorted(result["configured"]) == ["mimo", "venice"]

    chat = [m[0] for m in pr.picker_models("venice")]
    assert chat == [
        "venice::big-chat",
        "venice::small-chat",
    ]  # image/video never reach the chat picker
    assert {m[0] for m in pr.voice_models("venice")} == {
        "venice::voice-out",
        "venice::voice-in",
    }
    assert target.exists() and link.is_symlink()  # the keychain link survives


def test_a_second_run_changes_nothing_and_leaves_no_new_keychain_backups(home):
    tmp, link, target = home
    pr.configure_from_text("find my keys")
    before = sorted(p.name for p in tmp.iterdir())
    again = pr.configure_from_text("find my keys")
    assert again["status"] == "nothing_new"
    assert sorted(p.name for p in tmp.iterdir()) == before


def test_no_balance_still_lists_every_model(home, fake_provider):
    # A 402 is an empty wallet, not a broken key; the models must stay selectable.
    tmp, link, target = home
    pr.configure_from_text("configure my venice key")
    assert len(pr.picker_models("venice")) == 2
    assert pr.get_provider_record("venice")["status"] == "ok"
    pr.mark_status("venice", "no_balance")
    assert pr.get_provider_record("venice")["status"] == "no_balance"
    assert len(pr.picker_models("venice")) == 2


# --- answering through a registered provider --------------------------------------


def test_registered_provider_answers_without_any_per_provider_code(home):
    import master_ai as ma

    pr.configure_from_text("configure my venice key")
    reply = ma._ask_registry(
        [{"role": "user", "content": "hi"}], "venice", "big-chat", "big-chat"
    )
    assert reply == "hello from fake"


def test_empty_wallet_is_recorded_once_and_does_not_raise(home, fake_provider):
    import master_ai as ma

    pr.configure_from_text("configure my venice key")
    fake_provider[1]["chat"] = 402
    assert (
        ma._ask_registry(
            [{"role": "user", "content": "hi"}], "venice", "big-chat", "big-chat"
        )
        is None
    )
    assert pr.get_provider_record("venice")["status"] == "no_balance"


def test_chat_trigger_replies_in_plain_words_and_never_shows_a_key(home):
    import master_ai as ma

    reply = ma._try_provider_setup_intent(
        f"configure my venice key {VENICE_KEY} please"
    )
    assert reply and "venice" in reply.lower()
    for secret in (VENICE_KEY, PLAN_KEY, FAKE_KEY):
        assert secret not in reply
    assert ma._try_provider_setup_intent("how do I configure my venice key?") is None


def test_find_my_keys_leaves_natively_handled_providers_alone(home, monkeypatch):
    # OpenRouter, NVIDIA etc. have curated live pickers; a registry record would replace them.
    tmp, link, target = home
    os.chmod(target, 0o600)
    target.write_text(target.read_text() + "OPENROUTER_API_KEY=" + "o" * 32 + "\n")
    os.chmod(target, 0o400)
    result = pr.configure_from_text("find my keys")
    assert "openrouter" not in result["configured"]
    assert pr.get_provider_record("openrouter") is None


def test_find_my_keys_registers_the_paygo_lane_when_both_keys_exist(home):
    tmp, link, target = home
    os.chmod(target, 0o600)
    target.write_text(
        target.read_text() + "MIMO_API_KEY=" + FAKE_KEY + "\n", encoding="utf-8"
    )
    os.chmod(target, 0o400)
    result = pr.configure_from_text("go find my keys")
    assert "mimo" in result["configured"]
    assert "mimo-paygo" in result["configured"]
    assert pr.get_provider_record("mimo")["key_name"] == "MIMO_TOKENPLAN_API_KEY"
    assert pr.get_provider_record("mimo-paygo")["key_name"] == "MIMO_API_KEY"


def test_token_plan_setup_mentions_coding_tools_only(home):
    result = pr.configure_from_text("configure my MiMo key")
    assert "Token Plan keys are for coding tools only" in result["message"]


def test_refresh_all_is_detected_and_refreshes_registered_providers(home):
    tmp, link, target = home
    pr.configure_from_text("configure my MiMo key")
    assert pr.looks_like_refresh_request("refresh providers")
    assert not pr.looks_like_setup_request("refresh providers")
    result = pr.refresh_all_providers()
    assert result["status"] == "ok"
    assert "mimo" in result["providers"]
    assert pr.get_provider_record("mimo")["status"] == "ok"


def test_refresh_reply_never_shows_a_key(home):
    import master_ai as ma

    pr.configure_from_text("configure my MiMo key")
    reply = ma._try_provider_refresh("refresh providers")
    assert reply
    for secret in (PLAN_KEY, VENICE_KEY, FAKE_KEY):
        assert secret not in reply


@pytest.mark.parametrize(
    "text",
    [
        "Screenshot my provider key box and add it to the file",
        "Run the test for the provider key and tick it in PROGRESS",
        "Fix the file where I keep my provider key",
        "Add the provider key to the test fixture",
        "Tick the provider key box in PROGRESS",
    ],
)
def test_provider_setup_intent_ignores_task_text(text):
    assert pr.looks_like_setup_request(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "configure my venice key",
        "set up my MiMo key",
        "add my venice API key",
        "find my keys",
        "go find my keys",
    ],
)
def test_provider_setup_intent_fires_on_clear_first_person(text):
    assert pr.looks_like_setup_request(text) is True


def test_provider_setup_intent_questions_do_not_fire():
    assert pr.looks_like_setup_request("how do I configure my venice key?") is False


def test_mimo_paygo_provider_is_labelled_in_picker(home):
    tmp, link, target = home
    os.chmod(target, 0o600)
    target.write_text(
        target.read_text() + "MIMO_API_KEY=" + FAKE_KEY + "\n", encoding="utf-8"
    )
    os.chmod(target, 0o600)
    result = pr.configure_from_text("go find my keys")
    assert "mimo-paygo" in result["configured"]
    assert "Pay-As-You-Go" in pr.PROVIDER_TABLE["mimo-paygo"]["display_name"]
    assert pr.picker_models("mimo-paygo")


def test_try_provider_setup_intent_ignores_task_text(home):
    import master_ai as ma

    assert (
        ma._try_provider_setup_intent(
            "Screenshot my provider key box and add it to the file"
        )
        is None
    )
    assert (
        ma._try_provider_setup_intent(
            "Run the test for the provider key and tick it in PROGRESS"
        )
        is None
    )
