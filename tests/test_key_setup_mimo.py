"""Behavioral tests for MiMo setup: both key lanes, symlink safety, no leaks."""

import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

import provider_registry as pr
import secret_redact
import session_store
import setup_email

MODELS = [
    "mimo-v2.6-flash",
    "mimo-v2.6-pro",
    "mimo-v2.6-pro-ultraspeed",
    "mimo-v2.5-asr",
    "mimo-v2.5-tts",
    "mimo-v2.5-tts-voiceclone",
    "mimo-v2.5-tts-voicedesign",
]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": m} for m in MODELS]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


@pytest.fixture()
def fake_mimo_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()


def _keychain(tmp: Path, text: str) -> tuple[Path, Path]:
    target = tmp / "master_ai_keys"
    target.write_text(text, encoding="utf-8")
    os.chmod(target, 0o400)
    link = tmp / ".master_ai_keys"
    link.symlink_to(target)
    return link, target


def test_plan_key_is_default_and_symlink_survives(tmp_path, fake_mimo_server):
    link, target = _keychain(
        tmp_path,
        "MIMO_API_KEY=sk-" + "a" * 40 + "\n"
        "MIMO_TOKENPLAN_API_KEY=tp-" + "b" * 49 + "\n",
    )
    registry = tmp_path / "providers.json"

    result = pr.configure_provider(
        "mimo",
        keychain=link,
        registry=registry,
        base_url=fake_mimo_server,
        timeout=2,
    )

    assert result["status"] == "ok"
    assert result["key_name"] == "MIMO_TOKENPLAN_API_KEY"
    assert result["models_count"] == 7
    assert result["chat_models"] == 3
    assert result["speech_models"] == 4

    record = pr.get_provider_record("mimo", registry)
    assert record is not None
    assert record["base_url"] == fake_mimo_server
    assert result["key_name"] == "MIMO_TOKENPLAN_API_KEY"

    assert link.is_symlink()
    assert stat.S_ISLNK(link.lstat().st_mode)
    assert stat.S_IMODE(target.stat().st_mode) == 0o400

    pins = [row[0] for row in pr.picker_models("mimo", registry=registry)]
    assert "mimo-flash" in pins
    assert "mimo-pro" in pins
    assert "mimo-ultraspeed" in pins
    assert len(pr.voice_models("mimo", registry=registry)) == 4


def test_paygo_key_uses_paygo_base(tmp_path, fake_mimo_server):
    link, target = _keychain(tmp_path, "MIMO_API_KEY=sk-" + "a" * 40 + "\n")
    registry = tmp_path / "providers.json"

    result = pr.configure_provider(
        "mimo",
        keychain=link,
        registry=registry,
        base_url=fake_mimo_server,
        timeout=2,
    )

    assert result["status"] == "ok"
    assert result["key_name"] == "MIMO_API_KEY"
    record = pr.get_provider_record("mimo", registry)
    assert record["base_url"] == fake_mimo_server


def test_existing_name_is_not_overwritten(tmp_path, fake_mimo_server):
    link, target = _keychain(tmp_path, "MIMO_TOKENPLAN_API_KEY=tp-" + "old" * 30 + "\n")
    registry = tmp_path / "providers.json"
    before = target.read_text(encoding="utf-8")

    result = pr.configure_provider(
        "mimo",
        key="tp-" + "new" * 30,
        keychain=link,
        registry=registry,
        base_url=fake_mimo_server,
        timeout=2,
    )

    assert result["status"] == "exists"
    assert target.read_text(encoding="utf-8") == before
    assert not registry.exists()


def test_setup_flow_leaks_key_only_into_keychain(tmp_path, fake_mimo_server):
    link, target = _keychain(tmp_path, "OTHER_API_KEY=abcdefghijklmnop\n")
    registry = tmp_path / "providers.json"
    fake_key = "sk-" + "f" * 40

    result = pr.configure_provider(
        "mimo",
        key=fake_key,
        keychain=link,
        registry=registry,
        base_url=fake_mimo_server,
        timeout=2,
    )
    dumped = json.dumps(result, default=str)

    assert fake_key not in dumped
    assert fake_key in target.read_text(encoding="utf-8")
    assert not registry.exists() or fake_key not in registry.read_text(encoding="utf-8")

    for path in tmp_path.rglob("*"):
        if path in (target, link) or path.is_symlink() or not path.is_file():
            continue
        assert fake_key not in path.read_text(encoding="utf-8", errors="replace")


def test_configure_from_text_prefers_plan_with_fake_server(tmp_path, fake_mimo_server):
    link, target = _keychain(
        tmp_path,
        "MIMO_API_KEY=sk-" + "a" * 40 + "\n"
        "MIMO_TOKENPLAN_API_KEY=tp-" + "b" * 49 + "\n",
    )
    registry = tmp_path / "providers.json"

    result = pr.configure_from_text(
        "go find the key and configure my MiMo provider",
        keychain=link,
        registry=registry,
        base_urls={"mimo": fake_mimo_server},
        timeout=2,
    )

    assert result["status"] == "ok"
    assert result["key_name"] == "MIMO_TOKENPLAN_API_KEY"
    assert result["models_count"] == 7


def test_unknown_provider_asks_instead_of_guessing(tmp_path):
    link, target = _keychain(tmp_path, "SOMETHING_API_KEY=abcdefghijklmnop\n")
    registry = tmp_path / "providers.json"

    result = pr.configure_from_text(
        "configure my mystery provider",
        keychain=link,
        registry=registry,
        timeout=2,
    )

    assert result["status"] in ("needs_provider", "needs_key")
    assert not registry.exists()


def test_secret_redaction_masks_key_shapes_and_fields():
    fake = "sk-" + "f" * 40
    out = secret_redact.redact_secrets(f"here {fake} and tp-{'x' * 40}")
    assert fake not in out
    assert secret_redact.HIDDEN in out

    state = {"api_key": fake, "note": f"use {fake}"}
    assert fake not in json.dumps(secret_redact.redact_mapping(state))


def test_setup_email_write_preserves_symlink_and_mode(tmp_path):
    target = tmp_path / "master_ai_keys"
    target.write_text("OLD_API_KEY=abcdefghijklmnop\n", encoding="utf-8")
    os.chmod(target, 0o400)
    link = tmp_path / ".master_ai_keys"
    link.symlink_to(target)

    old = setup_email.KEYS_FILE
    try:
        setup_email.KEYS_FILE = link
        setup_email.write_keys({"NEW_API_KEY": "qrstuvwxyz123456"})
    finally:
        setup_email.KEYS_FILE = old

    assert link.is_symlink()
    assert "OLD_API_KEY=abcdefghijklmnop" in target.read_text(encoding="utf-8")
    assert "NEW_API_KEY=qrstuvwxyz123456" in target.read_text(encoding="utf-8")
    assert stat.S_IMODE(target.stat().st_mode) == 0o400


def test_setup_wizard_write_preserves_symlink_and_mode(tmp_path):
    import setup_wizard

    target = tmp_path / "master_ai_keys"
    target.write_text("MIMO_API_KEY=sk-" + "a" * 40 + "\n", encoding="utf-8")
    os.chmod(target, 0o400)
    link = tmp_path / ".master_ai_keys"
    link.symlink_to(target)

    old = setup_wizard.KEYS_FILE
    try:
        setup_wizard.KEYS_FILE = link
        setup_wizard._write_keys({"mimo_plan": "tp-" + "b" * 49})
    finally:
        setup_wizard.KEYS_FILE = old

    assert link.is_symlink()
    text = target.read_text(encoding="utf-8")
    assert "MIMO_API_KEY=sk-" + "a" * 40 in text
    assert "MIMO_TOKENPLAN_API_KEY=tp-" + "b" * 49 in text
    assert stat.S_IMODE(target.stat().st_mode) == 0o400


def test_save_session_redacts_chat_summary_and_state(tmp_path):
    fake_key = "sk-" + "g" * 40
    fake_master = SimpleNamespace(
        _SAVE_LOCK=threading.Lock(),
        CHATS_DIR=tmp_path,
        SESSION_TS=123,
        _fmt_ampm=lambda: "2026-12-18 05:00 PM",
        CHARS_SINCE_SAVE=0,
        summarize_session=lambda history: ("Title", "summary"),
        play_anim=lambda *args, **kwargs: None,
        C="",
        X="",
        log=lambda *args, **kwargs: None,
        _LAST_BLOCKED_ACTION={},
        _LAST_DENIED_ACTION={},
        _LAST_HOOK_BLOCK={},
        _LAST_LIVE_TYPED_ACTIONS={},
        PENDING_CONTINUATION=None,
        PENDING_PLAN_TEXT=None,
        PENDING_PLAN_REQUEST=None,
        MODE="",
    )
    history = [
        {"role": "user", "content": f"my key is {fake_key}"},
        {"role": "assistant", "content": f"ok {fake_key}"},
    ]
    session_store.save_session(fake_master, history, silent=True)

    saved = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in tmp_path.glob("*")
        if p.is_file()
    )
    assert fake_key not in saved
    assert secret_redact.HIDDEN in saved


def test_cache_store_and_lookup_redact_reply(tmp_path, monkeypatch):
    import master_ai

    monkeypatch.setattr(master_ai, "CACHE_FILE", tmp_path / "cache.json")
    fake_key = "sk-" + "h" * 40
    master_ai.cache_store("question", f"ok {fake_key}")

    cache_text = (tmp_path / "cache.json").read_text(encoding="utf-8")
    assert fake_key not in cache_text
    assert secret_redact.HIDDEN in cache_text
    assert fake_key not in (master_ai.cache_lookup("question") or "")
