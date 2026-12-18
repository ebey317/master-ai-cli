"""Startup key gate for Master AI.

master_ai requires either (a) at least one provider API key in
``~/.master_ai_keys`` — paste any key and setup_keys.sh auto-detects which
provider it belongs to — or (b) a running local Ollama server. If neither
is present, ``ensure_ready()`` prints a banner and launches the interactive
bash key prompt (``setup_keys.sh``) in the current terminal, then
re-checks. Still nothing -> exit 1 with instructions.

Routing itself stays in ``master_ai.detect_route()``: it reads the same
keys file and auto-picks the best lane (groq fast lane, openrouter deep
lane, gemini free tier, fireworks fallback, cerebras opt-in, local Ollama
default). This module only answers one question: *can we run at all?*

Public API:
    check_ready() -> dict   {"ready": bool, "lanes": {...}, "problems": [...]}
    ensure_ready() -> None  block until ready or exit(1); runs the bash prompt
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

KEYS_FILE = Path(os.environ.get("MASTER_AI_KEYS_FILE", Path.home() / ".master_ai_keys"))
OLLAMA_URL = "http://localhost:11434"

# Cloud providers the router actually consumes (see master_ai.detect_route).
CLOUD_PROVIDERS = ("groq", "openrouter", "gemini", "fireworks", "cerebras", "nvidia")
# Optional extras that enrich routing but are never required to run.
OPTIONAL_PROVIDERS = ("brave", "serper", "firecrawl")

# 2026-09-26: was a hand-copied duplicate of master_ai.py's _KV_KEY_MAP/
# _parse_kv_keys, missing 8 provider mappings it had already gained
# (Poolside, QwenCloud, Tinyfish, Telegram, OpenCode Go, Firecrawl,
# NVIDIA's second key) and never filtering placeholder/redacted values at
# all. Extracted to keychain_kv.py as one shared source — see that
# module's docstring.
from keychain_kv import parse_kv_keys as _parse_kv_keys


def _find_setup_script() -> Path | None:
    """Locate setup_keys.sh: beside this module, in ~/scripts (install.sh
    copies everything there), or in the current directory."""
    candidates = [
        Path(__file__).with_name("setup_keys.sh"),
        Path.home() / "scripts" / "setup_keys.sh",
        Path.cwd() / "setup_keys.sh",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _load_keys() -> dict:
    try:
        text = KEYS_FILE.read_text()
    except Exception:
        return {}
    try:
        return json.loads(text)
    except Exception:
        return _parse_kv_keys(text)


def _ollama_alive(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def check_ready() -> dict:
    """Inspect the current configuration without touching the terminal."""
    keys = _load_keys()
    lanes = {
        "local_ollama": _ollama_alive(),
        **{p: bool(str(keys.get(p) or "").strip()) for p in CLOUD_PROVIDERS},
    }
    extras = {p: bool(str(keys.get(p) or "").strip()) for p in OPTIONAL_PROVIDERS}
    ready = lanes["local_ollama"] or any(lanes[p] for p in CLOUD_PROVIDERS)

    problems = []
    if not ready:
        problems.append(
            "No API key configured and no local Ollama server detected. "
            "Master AI needs at least one lane to run."
        )
    return {
        "ready": ready,
        "lanes": lanes,
        "extras": extras,
        "problems": problems,
        "keys_file": str(KEYS_FILE),
    }


def _print_banner(state: dict) -> None:
    lanes = state["lanes"]
    print("=" * 64)
    print("  MASTER AI — STARTUP CHECK")
    print("=" * 64)
    for name, ok in lanes.items():
        mark = "\033[32m✓\033[0m" if ok else "\033[31m✗\033[0m"
        print(f"  {mark} {name:<14} {'available' if ok else 'not configured'}")
    print("-" * 64)
    for p in state["problems"]:
        print(f"  \033[33m{p}\033[0m")
    print()
    print(f"  Keys file: {state['keys_file']}")
    print("=" * 64)


def _run_bash_prompt() -> bool:
    """Launch the interactive bash key prompt in the user's terminal."""
    script = _find_setup_script()
    if script is None:
        print("  setup_keys.sh not found (looked beside gate.py, ~/scripts/, and cwd)")
        return False
    print("  Launching interactive key setup...\n")
    try:
        subprocess.run(["bash", str(script)], check=False)
        return True
    except Exception as e:
        print(f"  setup_keys.sh failed: {e}")
        return False


def _run_setup_wizard() -> bool:
    """Run the plain first-run flow when there is no usable lane.

    Returns True when the wizard ran (even if it ended with no lane), False
    when it could not be imported or crashed. The gate only falls back to the
    old bash key prompt when setup never ran.
    """
    try:
        import setup_wizard
    except Exception as e:
        print(f"  setup wizard unavailable: {e}")
        return False
    try:
        setup_wizard.run_setup_if_first_run()
        return True
    except Exception as e:
        print(f"  setup wizard error: {e}")
        return False


def _first_run_pending() -> bool:
    """True when keys or a default model are missing, even if a lane is up."""
    try:
        import setup_wizard
    except Exception:
        return False
    try:
        return setup_wizard.first_run_needed()
    except Exception:
        return False


def ensure_ready() -> None:
    """Block until a usable lane exists; exit(1) otherwise.

    Flow: check -> if a lane exists but setup is incomplete, run the plain
    first-run wizard to pick a model -> re-check. If setup never ran, fall
    back to the old bash key prompt. If setup completed but still has no
    lane, exit with instructions instead of starting a dead session.
    """
    state = check_ready()
    pending = _first_run_pending() if state["ready"] else True
    if state["ready"] and not pending:
        return

    ran_wizard = _run_setup_wizard() if pending else False
    state = check_ready()
    if state["ready"]:
        print(
            "\n  \033[32m✓ Ready.\033[0m Lanes detected: "
            + ", ".join(k for k, v in state["lanes"].items() if v)
        )
        return

    if not ran_wizard:
        _print_banner(state)
        _run_bash_prompt()
        state = check_ready()
        if state["ready"]:
            print(
                "\n  \033[32m✓ Ready.\033[0m Lanes detected: "
                + ", ".join(k for k, v in state["lanes"].items() if v)
            )
            return

    print(
        "\n  \033[31m✗ Master AI cannot start without an API key or local Ollama.\033[0m"
    )
    print("    Fix it with one of:")
    print("      bash setup_keys.sh          # paste any provider key — auto-detected")
    print(
        "      curl -fsSL https://ollama.com/install.sh | sh   # local models, no key"
    )
    print("      master-ai --setup           # full interactive setup wizard")
    sys.exit(1)
