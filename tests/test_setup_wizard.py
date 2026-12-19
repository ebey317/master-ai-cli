"""Tests for setup/uninstall/install CLI help paths."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_root(name: str, filename: str):
    """Load a repo-root module by path so ~/scripts can't shadow it."""
    path = REPO_ROOT / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = _load_root("gate", "gate.py")

# Import the repo-root wizard by path. `~/scripts/setup_wizard.py` is a
# symlink to the CLI checkout and must not shadow this module.
_SPEC = importlib.util.spec_from_file_location(
    "setup_wizard", REPO_ROOT / "setup_wizard.py"
)
sw = importlib.util.module_from_spec(_SPEC)
sys.modules["setup_wizard"] = sw
_SPEC.loader.exec_module(sw)

# Built from two parts so the repo secret scanner does not flag a fake key.
FAKE_DEEPSEEK_KEY = "sk-" + "abcdefghijklmnopqrstuvwxyz1234567890"

SETUP_WIZARD = REPO_ROOT / "setup_wizard.py"
UNINSTALL_WIZARD = REPO_ROOT / "uninstall_wizard.py"
INSTALL_SH = REPO_ROOT / "install.sh"


def _home_files(home: Path) -> list[str]:
    """Return paths under home that look like Master AI state."""
    out = []
    for p in home.rglob("*"):
        rel = p.relative_to(home).as_posix()
        if p.is_file() and (
            ".master_ai" in rel
            or "scripts" in rel.split("/")[:1]
            or ".local/bin" in rel
        ):
            out.append(rel)
    return out


def test_setup_wizard_help_exits_cleanly(tmp_path):
    """`python3 setup_wizard.py --help` prints usage and writes nothing."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    result = subprocess.run(
        [sys.executable, str(SETUP_WIZARD), "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert "master-ai --setup" in result.stdout
    assert "API keys" in result.stdout
    assert "MCLI_SKIP_SETUP" in result.stdout
    assert _home_files(home) == [], f"unexpected files created: {_home_files(home)}"


def test_uninstall_wizard_help_exits_cleanly(tmp_path):
    """`python3 uninstall_wizard.py --help` prints usage, no menu/clear/cancel."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    result = subprocess.run(
        [sys.executable, str(UNINSTALL_WIZARD), "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert "master-ai --uninstall" in result.stdout
    assert "total wipe" in result.stdout.lower()
    assert "Cancelled" not in result.stdout
    assert "Choice" not in result.stdout
    assert "\033[" not in result.stdout, "--help should not clear the screen"
    assert _home_files(home) == [], f"unexpected files created: {_home_files(home)}"


def test_install_sh_help_exits_cleanly(tmp_path):
    """`bash install.sh --help` prints usage before any side effect."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    result = subprocess.run(
        ["bash", str(INSTALL_SH), "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert "Usage: bash install.sh" in result.stdout
    assert "no dry-run" in result.stdout
    assert "~/scripts" in result.stdout
    assert _home_files(home) == [], f"unexpected files created: {_home_files(home)}"


def test_install_sh_key_helper_detects_provider_from_prefix(tmp_path):
    """install.sh's shared helper must save csk-, fw_ and sk- keys to ~/.master_ai_keys."""
    home = tmp_path / "home"
    home.mkdir()
    keys_file = home / ".master_ai_keys"

    # Extract the bash helper function from install.sh so we can run it
    # without executing the rest of the installer.
    text = INSTALL_SH.read_text()
    start = text.find("_save_detected_key() {")
    assert start != -1, "_save_detected_key helper not found in install.sh"
    end = text.find("\n}\n", start)
    assert end != -1, "could not find end of _save_detected_key helper"
    helper = text[start : end + 3]

    helper_file = tmp_path / "helper.sh"
    helper_file.write_text(helper)

    env = {**os.environ, "HOME": str(home)}
    script = (
        f'source "{helper_file}"; '
        '_save_detected_key "csk-abcdefghijklmnopqrstuvwxyz1234567890"; '
        '_save_detected_key "fw_abcdefghijklmnopqrstuvwxyz1234567890"; '
        f'_save_detected_key "{FAKE_DEEPSEEK_KEY}"'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert "cerebras: saved as PRIMARY" in result.stdout
    assert "fireworks: saved as PRIMARY" in result.stdout
    assert "deepseek: saved as PRIMARY" in result.stdout

    data = json.loads(keys_file.read_text())
    assert data["cerebras"] == "csk-abcdefghijklmnopqrstuvwxyz1234567890"
    assert data["fireworks"] == "fw_abcdefghijklmnopqrstuvwxyz1234567890"
    assert data["deepseek"] == FAKE_DEEPSEEK_KEY


def test_first_run_flow_writes_hidden_key_model_and_tour(tmp_path, monkeypatch, capsys):
    """Plain setup writes a hidden key, a default model, and the three-line tour."""
    monkeypatch.setattr(sw, "KEYS_FILE", tmp_path / ".master_ai_keys")
    monkeypatch.setattr(sw, "MODEL_FILE", tmp_path / ".master_ai_active_model")
    monkeypatch.setattr(sw, "SETUP_DONE_FILE", tmp_path / ".master_ai_setup_done")
    key = "test-openrouter-key"
    monkeypatch.setattr(sw, "_choose_provider", lambda keys: "openrouter")
    monkeypatch.setattr(sw, "_read_secret", lambda prompt: key)
    monkeypatch.setattr(sw, "_ollama_models", lambda: [])
    monkeypatch.setattr(sw, "_choose_model", lambda keys: "openrouter")

    saved = sw._run_plain_setup()

    assert saved["openrouter"] == key
    assert json.loads(sw.KEYS_FILE.read_text())["openrouter"] == key
    assert sw.MODEL_FILE.read_text().strip() == "openrouter"
    assert sw.SETUP_DONE_FILE.exists()

    out = capsys.readouterr().out
    assert "/help" in out
    assert "/theme" in out
    assert "/agents" in out
    assert key not in out


def test_plain_setup_without_lane_does_not_mark_done(tmp_path, monkeypatch, capsys):
    """No key and no local model means setup is not marked complete."""
    monkeypatch.setattr(sw, "KEYS_FILE", tmp_path / ".master_ai_keys")
    monkeypatch.setattr(sw, "MODEL_FILE", tmp_path / ".master_ai_active_model")
    monkeypatch.setattr(sw, "SETUP_DONE_FILE", tmp_path / ".master_ai_setup_done")
    monkeypatch.setattr(sw, "_choose_provider", lambda keys: None)
    monkeypatch.setattr(sw, "_ollama_models", lambda: [])

    saved = sw._run_plain_setup()

    assert saved == {}
    assert not sw.KEYS_FILE.exists()
    assert not sw.MODEL_FILE.exists()
    assert not sw.SETUP_DONE_FILE.exists()
    assert "No model lane" in capsys.readouterr().out


def test_first_run_needed_until_keys_and_model_exist(tmp_path, monkeypatch):
    """Setup runs when either keys or the default model is missing."""
    monkeypatch.setattr(sw, "KEYS_FILE", tmp_path / ".master_ai_keys")
    monkeypatch.setattr(sw, "MODEL_FILE", tmp_path / ".master_ai_active_model")
    monkeypatch.setattr(sw, "SETUP_DONE_FILE", tmp_path / ".master_ai_setup_done")
    assert sw.first_run_needed() is True

    sw.KEYS_FILE.write_text("{}\n")
    assert sw.first_run_needed() is True

    sw.MODEL_FILE.write_text("openrouter\n")
    assert sw.first_run_needed() is False

    sw.MODEL_FILE.unlink()
    assert sw.first_run_needed() is True

    monkeypatch.setenv("MCLI_SKIP_SETUP", "1")
    assert sw.first_run_needed() is False


def test_clear_screen_uses_cls_on_windows_and_clear_elsewhere(monkeypatch):
    """The clear command must not assume a POSIX shell."""
    calls = []
    monkeypatch.setattr(sw.os, "system", lambda cmd: calls.append(cmd) or 0)

    monkeypatch.setattr(sw.os, "name", "nt")
    sw._clear_screen()
    assert calls[-1] == "cls"

    monkeypatch.setattr(sw.os, "name", "posix")
    sw._clear_screen()
    assert calls[-1] == "clear"


def test_read_secret_uses_getpass_not_echoing_input(monkeypatch):
    """Key entry goes through getpass, not ordinary input."""
    prompts = []

    def fake_getpass(prompt):
        prompts.append(prompt)
        return "hidden-value"

    monkeypatch.setattr(sw.getpass, "getpass", fake_getpass)
    assert sw._read_secret("Paste key: ") == "hidden-value"
    assert prompts == ["Paste key: "]


def test_gate_runs_setup_wizard_before_bash_prompt(monkeypatch):
    """The gate reaches the wizard first and skips bash when it fixes the lane."""
    calls = {"wizard": 0, "bash": 0}
    ready = {"value": False}

    def check_ready():
        if calls["wizard"]:
            ready["value"] = True
        return {
            "ready": ready["value"],
            "lanes": {"openrouter": ready["value"]},
            "problems": [],
            "keys_file": "keys",
        }

    monkeypatch.setattr(gate, "check_ready", check_ready)
    monkeypatch.setattr(
        gate,
        "_run_setup_wizard",
        lambda: calls.__setitem__("wizard", calls["wizard"] + 1) or True,
    )
    monkeypatch.setattr(
        gate,
        "_run_bash_prompt",
        lambda: calls.__setitem__("bash", calls["bash"] + 1) or False,
    )
    monkeypatch.setattr(gate, "_print_banner", lambda state: None)

    gate.ensure_ready()

    assert calls["wizard"] == 1
    assert calls["bash"] == 0


def test_gate_exits_when_setup_leaves_no_lane(monkeypatch):
    """A completed-but-lane-less setup exits instead of starting dead."""
    monkeypatch.setattr(
        gate,
        "check_ready",
        lambda: {
            "ready": False,
            "lanes": {},
            "problems": ["none"],
            "keys_file": "keys",
        },
    )
    monkeypatch.setattr(gate, "_run_setup_wizard", lambda: True)
    monkeypatch.setattr(gate, "_run_bash_prompt", lambda: False)
    monkeypatch.setattr(gate, "_print_banner", lambda state: None)

    with pytest.raises(SystemExit) as exc:
        gate.ensure_ready()
    assert exc.value.code == 1


def test_gate_falls_back_to_bash_when_wizard_missing(monkeypatch):
    """Without a wizard the old bash key prompt remains the fallback."""
    calls = {"wizard": 0, "bash": 0}
    ready = {"value": False}

    def check_ready():
        if calls["bash"]:
            ready["value"] = True
        return {
            "ready": ready["value"],
            "lanes": {"openrouter": ready["value"]},
            "problems": [],
            "keys_file": "keys",
        }

    monkeypatch.setattr(gate, "check_ready", check_ready)
    monkeypatch.setattr(
        gate,
        "_run_setup_wizard",
        lambda: calls.__setitem__("wizard", calls["wizard"] + 1) or False,
    )
    monkeypatch.setattr(
        gate,
        "_run_bash_prompt",
        lambda: calls.__setitem__("bash", calls["bash"] + 1) or True,
    )
    monkeypatch.setattr(gate, "_print_banner", lambda state: None)

    gate.ensure_ready()

    assert calls["wizard"] == 1
    assert calls["bash"] == 1


def test_gate_picks_model_when_ready_but_setup_pending(monkeypatch):
    """A lane alone is not enough when keys or the default model are missing."""
    calls = {"wizard": 0, "bash": 0}

    def check_ready():
        return {
            "ready": True,
            "lanes": {"openrouter": True},
            "problems": [],
            "keys_file": "keys",
        }

    monkeypatch.setattr(gate, "check_ready", check_ready)
    monkeypatch.setattr(gate, "_first_run_pending", lambda: True)
    monkeypatch.setattr(
        gate,
        "_run_setup_wizard",
        lambda: calls.__setitem__("wizard", calls["wizard"] + 1) or True,
    )
    monkeypatch.setattr(
        gate,
        "_run_bash_prompt",
        lambda: calls.__setitem__("bash", calls["bash"] + 1) or False,
    )

    gate.ensure_ready()

    assert calls["wizard"] == 1
    assert calls["bash"] == 0


def test_gate_skips_wizard_when_ready_and_complete(monkeypatch):
    """Complete setup must not nag on every startup."""
    calls = {"wizard": 0, "bash": 0}
    monkeypatch.setattr(
        gate,
        "check_ready",
        lambda: {
            "ready": True,
            "lanes": {"openrouter": True},
            "problems": [],
            "keys_file": "keys",
        },
    )
    monkeypatch.setattr(gate, "_first_run_pending", lambda: False)
    monkeypatch.setattr(
        gate,
        "_run_setup_wizard",
        lambda: calls.__setitem__("wizard", calls["wizard"] + 1) or True,
    )
    monkeypatch.setattr(
        gate,
        "_run_bash_prompt",
        lambda: calls.__setitem__("bash", calls["bash"] + 1) or False,
    )

    gate.ensure_ready()

    assert calls["wizard"] == 0
    assert calls["bash"] == 0


def test_tui_entry_runs_startup_gate_before_app(monkeypatch):
    """Direct TUI launch must run the startup gate (and first-run wizard)."""
    # The bug: `python master_ai.py` with a usable TUI called `_run_with_tui`
    # directly, skipping main()'s gate.ensure_ready(), so a fresh install
    # with keys but no default model never saw the first-run wizard.
    spec = importlib.util.spec_from_file_location(
        "master_ai_s1_tui", REPO_ROOT / "master_ai.py"
    )
    assert spec and spec.loader
    ma = importlib.util.module_from_spec(spec)
    sys.modules["master_ai_s1_tui"] = ma
    spec.loader.exec_module(ma)

    calls = []
    monkeypatch.setattr(gate, "ensure_ready", lambda: calls.append("gate"))
    monkeypatch.setattr(
        ma, "_ensure_sensei_app", lambda: (calls.append("ensure"), None)[1]
    )
    monkeypatch.setattr(ma, "main", lambda: calls.append("main"))

    ma._run_with_tui()

    assert calls == ["gate", "ensure", "main"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_first_run_model_list_never_offers_an_embedding_model(monkeypatch):
    """A new user's default model must be able to chat; embeddings cannot."""
    import io
    import json as _json

    import setup_wizard

    payload = _json.dumps(
        {"models": [{"name": "nomic-embed-text:v1.5"}, {"name": "qwen2.5:7b"}]}
    ).encode()

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(setup_wizard, "_ollama_present", lambda: True)
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp(payload))
    assert setup_wizard._ollama_models() == ["qwen2.5:7b"]
