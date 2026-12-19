"""Buyer in-place update: --update refreshes code, not customer choices.

A first install declines auto-start, TTS and the first-run wizard. The later
--update must refresh program files and commands only: it must not newly
enable those components, and it must leave keys and chat history untouched.
No network, no git, no real service changes (systemctl is stubbed).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FILES = ("install.sh", "brand.sh", "master.sh", "launch_master_ai.sh")
# Enter to begin, Yes to copy files, two blanks to skip the key prompt,
# 4 = decline TTS, 4 = decline auto-start, blank fallback key, 4 = skip first run.
DECLINE_INPUT = "\n1\n\n\n4\n4\n\n4\n"


def _bundle(tmp_path: Path, name: str, program: str) -> Path:
    bundle = tmp_path / name
    bundle.mkdir()
    for filename in FILES:
        shutil.copy(REPO / filename, bundle / filename)
    (bundle / "master_ai.py").write_text(program)
    (bundle / "tts_server.py").write_text("# tts present\n")
    (bundle / "first_run.sh").write_text(
        '#!/bin/bash\necho ran > "$HOME/.first_run_ran"\n'
    )
    services = bundle / "systemd"
    services.mkdir()
    (services / "master-ai-ui.service").write_text("[Unit]\nDescription=test\n")
    return bundle


def _env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    ctl = bin_dir / "systemctl"
    ctl.write_text('#!/bin/bash\necho "$*" >> "$FAKE_CTL_LOG"\nexit 0\n')
    ctl.chmod(0o755)

    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["PATH"] = os.pathsep.join([str(bin_dir), "/usr/bin", "/bin", "/usr/local/bin"])
    env["TERM"] = "dumb"
    env["FAKE_CTL_LOG"] = str(tmp_path / "ctl.log")
    env["SKIP_OLLAMA"] = "1"
    env["SKIP_MODELS"] = "1"
    # Deliberately no MASTER_AI_NONINTERACTIVE / APPROVE_ALL: an update that
    # depended on either would be auto-approving optional components again.
    env.pop("MASTER_AI_NONINTERACTIVE", None)
    env.pop("APPROVE_ALL", None)
    return env


def _autostart_enabled(tmp_path: Path) -> bool:
    unit = tmp_path / "home" / ".config" / "systemd" / "user" / "master-ai-ui.service"
    log = tmp_path / "ctl.log"
    ctl = log.read_text() if log.exists() else ""
    return unit.exists() or "enable" in ctl


def _customer_data(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    key = home / ".master_ai_keys"
    key.write_text("placeholder-not-a-real-key\n")
    config = home / ".master_ai_profiles" / "default" / "config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"name": "default", "history_marker": "keep-me"}))
    return key, config


def test_first_install_declines_autostart_then_update_keeps_it_off(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    target = home / "scripts"
    target.mkdir()

    old = _bundle(tmp_path, "old-bundle", "OLD VERSION\n")
    new = _bundle(tmp_path, "new-bundle", "NEW VERSION 2\n")
    key, config = _customer_data(tmp_path)
    env = _env(tmp_path)

    first = subprocess.run(
        ["bash", str(old / "install.sh")],
        cwd=str(old),
        env=env,
        input=DECLINE_INPUT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert first.returncode == 0, first.stdout[-2000:] + first.stderr[-2000:]
    assert not _autostart_enabled(tmp_path), "first install enabled auto-start"
    assert target.joinpath("master_ai.py").read_text() == "OLD VERSION\n"

    update = subprocess.run(
        ["bash", str(new / "install.sh"), "--update"],
        cwd=str(new),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert update.returncode == 0, update.stdout[-2000:] + update.stderr[-2000:]

    # Program files and commands refreshed.
    assert (target / "master_ai.py").read_text() == "NEW VERSION 2\n"
    assert (home / ".local" / "bin" / "master").exists()
    assert (home / ".local" / "bin" / "sensei").exists()

    # Customer data and earlier choices untouched.
    assert key.read_text() == "placeholder-not-a-real-key\n"
    assert json.loads(config.read_text())["history_marker"] == "keep-me"
    assert not _autostart_enabled(tmp_path), "update newly enabled auto-start"
    assert not (home / ".first_run_ran").exists(), "update ran the first-run wizard"
    assert "keeping earlier choice" in update.stdout


def test_update_refuses_when_nothing_is_installed(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    bundle = _bundle(tmp_path, "new-bundle", "NEW VERSION 2\n")
    proc = subprocess.run(
        ["bash", str(bundle / "install.sh"), "--update"],
        cwd=str(bundle),
        env=_env(tmp_path),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "No existing Master AI install" in proc.stderr
