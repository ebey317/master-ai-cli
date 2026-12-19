"""setup_wizard.py — interactive first-run setup for Master AI.

On a fresh GitHub clone the user has no ~/.master_ai_keys, no local models, and
no brand.sh splash. The first-run flow is plain and terminal-only:

  1. Shows a built-in ASCII splash / login header.
  2. Asks for a provider, then a hidden key (Enter skips it).
  3. Picks a default model (local, an explicit cloud lane, or smart routing)
     and writes ~/.master_ai_active_model.
  4. Prints a three-line /help, /theme, /agents tour.
  5. Writes ~/.master_ai_keys (chmod 600) and ~/.master_ai_setup_done.

`master-ai --setup` keeps the optional GitHub Models assistant for users who
want help talking through config. The GitHub token used there is NOT retained
for chat; it is only used during that setup session.

Env override:
    MCLI_SKIP_SETUP=1   — bypass the wizard entirely (useful for tests/CI).
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

KEYS_FILE = Path.home() / ".master_ai_keys"
PERMS_FILE = Path.home() / ".master_ai_permissions_done"
SETUP_DONE_FILE = Path.home() / ".master_ai_setup_done"
MODEL_FILE = Path.home() / ".master_ai_active_model"

GITHUB_MODELS_ENDPOINT = "https://models.inference.ai.azure.com/chat/completions"
GITHUB_MODELS_DEFAULT_MODEL = "gpt-4o"

COLORS = {
    "bold": "\033[1m",
    "green": "\033[1;32m",
    "cyan": "\033[1;36m",
    "yellow": "\033[33m",
    "red": "\033[91m",
    "dim": "\033[2m",
    "reset": "\033[0m",
}

C = COLORS

SPLASH = f"""{C["cyan"]}
    ███╗   ███╗ █████╗ ███████╗████████╗███████╗██████╗     █████╗ ██╗
    ████╗ ████║██╔══██╗██╔════╝╚══██╔══╝██╔════╝██╔══██╗   ██╔══██╗██║
    ██╔████╔██║███████║███████╗   ██║   █████╗  ██████╔╝   ███████║██║
    ██║╚██╔╝██║██╔══██║╚════██║   ██║   ██╔══╝  ██╔══██╗   ██╔══██║██║
    ██║ ╚═╝ ██║██║  ██║███████║   ██║   ███████╗██║  ██║██╗██║  ██║██║
    ╚═╝     ╚═╝╚═╝  ╚═╝╚══════╝   ╚═╝   ╚══════╝╚═╝  ╚═╝╚═╝╚═╝  ╚═╝╚═╝
{C["reset"]}
{C["bold"]}  Master AI — local-first agent CLI with vision, voice, MCP, and hybrid routing.{C["reset"]}
{C["dim"]}  Fresh clone detected. Let's get you configured in under two minutes.{C["reset"]}
"""

SYSTEM_PROMPT = """You are the Master AI setup assistant, running temporarily through GitHub Models.
Your job is to help the user configure their local-first AI agent.

Rules:
- Be concise. One short paragraph per turn.
- Ask clarifying questions when needed.
- Recommend a hybrid setup: local Ollama for privacy/free daily use, plus free-tier cloud keys for heavy reasoning, vision, or when Ollama is offline.
- Do not execute shell commands. Only give guidance and ask for keys.
- When the user is ready to save, guide them to type "save".
- When setup is complete, guide them to type "done".
- Never claim to be connected after setup ends.
"""

# Display metadata only — detection below is prefix-based, so pasting a key
# for any of these (or an unlisted provider) files it under the right name.
PROVIDERS = {
    "openrouter": {
        "label": "OpenRouter (free + paid models, one key unlocks many)",
        "key_name": "openrouter",
        "url": "https://openrouter.ai/settings/keys",
    },
    "groq": {
        "label": "Groq (free tier — Llama 3.3 70B, fast)",
        "key_name": "groq",
        "url": "https://console.groq.com/keys",
    },
    "gemini": {
        "label": "Google Gemini (free tier — 2.0 Flash, vision + web)",
        "key_name": "gemini",
        "url": "https://aistudio.google.com/app/apikey",
    },
    "openai": {
        "label": "OpenAI (paid — gpt-4o)",
        "key_name": "openai",
        "url": "https://platform.openai.com/api-keys",
    },
    "anthropic": {
        "label": "Anthropic (paid — Claude)",
        "key_name": "anthropic",
        "url": "https://console.anthropic.com/settings/keys",
    },
    "cerebras": {
        "label": "Cerebras (free tier — Qwen3-235B preview)",
        "key_name": "cerebras",
        "url": "https://cloud.cerebras.ai/platform/settings",
    },
    "fireworks": {
        # 2026-09-26: was "DeepSeek V3.1" — that model is confirmed dead
        # (Fireworks discontinued serverless support for it; see
        # master_ai.py's ask_cloud_fireworks_dsv3 for the live-verified
        # root cause). V4 Pro is the current serverless flagship.
        "label": "Fireworks (BYOK — DeepSeek V4)",
        "key_name": "fireworks",
        "url": "https://fireworks.ai/account/api-keys",
    },
    "deepseek": {
        "label": "DeepSeek (paid — R1 reasoning)",
        "key_name": "deepseek",
        "url": "https://platform.deepseek.com/api_keys",
    },
    "huggingface": {
        "label": "HuggingFace",
        "key_name": "huggingface",
        "url": "https://huggingface.co/settings/tokens",
    },
    "xai": {
        "label": "xAI (Grok)",
        "key_name": "xai",
        "url": "https://console.x.ai",
    },
    "nvidia": {
        "label": "NVIDIA NIM (Llama/Nemotron catalog)",
        "key_name": "nvidia",
        "url": "https://build.nvidia.com",
    },
}

PROVIDER_ORDER = tuple(PROVIDERS)


def _detect_provider(key: str) -> str | None:
    """Guess the provider from an API key's prefix, same map install.sh uses."""
    if key.startswith("gsk_"):
        return "groq"
    if key.startswith("sk-ant-"):
        return "anthropic"
    if key.startswith("sk-or-v1-"):
        return "openrouter"
    if key.startswith("sk-proj-"):
        return "openai"
    if key.startswith("hf_"):
        return "huggingface"
    if key.startswith("AIzaSy"):
        return "gemini"
    if key.startswith("xai-"):
        return "xai"
    if key.startswith("csk-"):
        return "cerebras"
    if key.startswith("fw_"):
        return "fireworks"
    if key.startswith("nvapi-"):
        return "nvidia"
    if key.startswith("sk-"):
        return "deepseek"
    return None


def _print(text: str = "") -> None:
    print(text)


def _input(prompt: str) -> str:
    return input(prompt).strip()


def _yes_no(prompt: str, default_no: bool = True) -> bool:
    suffix = " [y/N] " if default_no else " [Y/n] "
    raw = input(prompt + suffix).strip().lower()
    if not raw:
        return not default_no
    return raw.startswith("y")


# 2026-09-26: was a hand-copied duplicate of master_ai.py's _KV_KEY_MAP/
# _parse_kv_keys, missing 8 mappings master_ai.py's copy had already
# gained (and vice versa — TELEGRAM_CHAT_ID existed only here, now folded
# into the shared map so it's not lost). Extracted to keychain_kv.py —
# see that module's docstring.
from keychain_kv import _KV_KEY_MAP
from keychain_kv import parse_kv_keys as _parse_kv_keys

_CANONICAL_NAME = {v: k for k, v in _KV_KEY_MAP.items() if k != "HF_TOKEN"}


def _write_keys(keys: dict) -> None:
    """Write keys back. If KEYS_FILE is a symlink into the canonical KV
    keychain, update it in place (KEY=VALUE, preserving other lines/
    comments) instead of replacing the symlink with a JSON blob — that
    would orphan it from every other consumer (CLAF, keychain.sh)."""
    try:
        target = KEYS_FILE.resolve() if KEYS_FILE.is_symlink() else KEYS_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text("")
        existing_text = target.read_text() if target.exists() else ""
        is_kv = bool(existing_text.strip()) and not existing_text.lstrip().startswith(
            "{"
        )

        if is_kv or (target != KEYS_FILE and not existing_text.strip()):
            lines = existing_text.splitlines()
            seen = set()
            for i, line in enumerate(lines):
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                name = stripped.split("=", 1)[0].strip()
                for short, val in keys.items():
                    if _CANONICAL_NAME.get(short) == name:
                        lines[i] = f"{name}={val}"
                        seen.add(short)
            for short, val in keys.items():
                if short in seen:
                    continue
                canonical = _CANONICAL_NAME.get(short)
                if canonical:
                    lines.append(f"{canonical}={val}")
            mode = (target.stat().st_mode & 0o777) if target.exists() else 0o600
            os.chmod(target, 0o600)
            try:
                target.write_text("\n".join(lines) + "\n")
            finally:
                os.chmod(target, mode or 0o400)
        else:
            mode = (target.stat().st_mode & 0o777) if target.exists() else 0o600
            os.chmod(target, 0o600)
            try:
                target.write_text(json.dumps(keys, indent=2) + "\n")
            finally:
                os.chmod(target, mode or 0o400)
    except OSError as e:
        _print(f"{C['red']}✗ Could not save keys to {KEYS_FILE}: {e}{C['reset']}")
        _print(
            f"{C['yellow']}  Next step: check that {KEYS_FILE.parent} exists and is writable,"
            f" then run: master-ai --setup{C['reset']}"
        )
        raise


def _load_keys() -> dict:
    if not KEYS_FILE.exists():
        return {}
    text = KEYS_FILE.read_text().strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except Exception:
        return _parse_kv_keys(text)


def _ollama_present() -> bool:
    return shutil.which("ollama") is not None


def _ollama_models() -> list[str]:
    """Return the model names Ollama reports locally, or [] if unavailable."""
    if not _ollama_present():
        return []
    try:
        import urllib.request

        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
            data = json.loads(r.read())
            # Embedding models cannot chat; offering one as the default
            # left a new user with a model that answers nothing.
            return [
                m.get("name", "")
                for m in data.get("models", [])
                if isinstance(m, dict)
                and m.get("name")
                and "embed" not in m.get("name", "").lower()
            ]
    except Exception:
        return []


def _ollama_has_models() -> bool:
    return bool(_ollama_models())


def _clear_screen() -> None:
    """Clear the terminal on Windows and POSIX without shell-specific surprises."""
    os.system("cls" if os.name == "nt" else "clear")


def _read_secret(prompt: str) -> str:
    """Read a hidden value. Never echoes it; callers must not print the result."""
    return getpass.getpass(prompt).strip()


def _choose_provider(keys: dict) -> str | None:
    """Ask which provider the next pasted key belongs to. None means skip."""
    _print(f"\n{C['bold']}Pick a provider{C['reset']} — the key you paste goes here.\n")
    for i, pid in enumerate(PROVIDERS, 1):
        label = PROVIDERS[pid]["label"]
        print(f"  {i}. {pid:<12} {label}")
    print("  0. Skip — I'll add a key later")
    while True:
        try:
            raw = _input("Provider [1]: ").strip()
        except (KeyboardInterrupt, EOFError):
            return None
        if not raw:
            return PROVIDER_ORDER[0]
        if raw.lower() in ("0", "skip", "s"):
            return None
        if raw.lower() in PROVIDERS:
            return raw.lower()
        if raw.isdigit() and 1 <= int(raw) <= len(PROVIDERS):
            return PROVIDER_ORDER[int(raw) - 1]
        _print(f"  ? Enter a number 1-{len(PROVIDERS)} or 0 to skip.")


def _setup_provider_key(keys: dict, provider: str) -> dict:
    """Prompt for one provider's key, hidden. A blank answer skips it."""
    spec = PROVIDERS.get(provider)
    if spec is None:
        return keys
    _print(f"\n{C['bold']}{spec['label']}{C['reset']}")
    _print(f"{C['dim']}Get a key: {spec['url']}{C['reset']}")
    _print(
        f"{C['dim']}Paste it now — it stays hidden. Enter to skip this provider.{C['reset']}"
    )
    try:
        key = _read_secret(f"  {provider} key (hidden, Enter to skip): ")
    except (KeyboardInterrupt, EOFError):
        _print(f"\n  {C['yellow']}Stopped setup.{C['reset']}")
        return keys
    if key:
        keys[provider] = key
        _print(f"  {C['green']}✓ Saved {provider} key (hidden){C['reset']}")
    else:
        _print(
            f"  {C['dim']}Skipped {provider}; add it later with: master-ai --setup{C['reset']}"
        )
    return keys


def _model_choices(keys: dict) -> list[tuple[str, str]]:
    """Build a short, honest model menu from what is actually configured."""
    choices: list[tuple[str, str]] = []
    local_models = _ollama_models()
    if local_models:
        choices.append(
            (local_models[0], f"LOCAL   · {local_models[0]} (on this machine)")
        )

    if keys.get("openrouter"):
        choices.extend(
            [
                ("openrouter", "CLOUD  · OpenRouter free auto (tries 120B, then 550B)"),
                ("nemotron", "CLOUD  · OpenRouter free · Nemotron 3 Super 120B"),
                ("hermes-405b", "CLOUD  · OpenRouter free · Nemotron 3 Ultra 550B"),
            ]
        )
    if keys.get("groq"):
        choices.append(
            ("groq::llama-3.3-70b-versatile", "CLOUD  · Groq free · Llama 3.3 70B")
        )
    if keys.get("nvidia"):
        choices.append(("nvidia", "CLOUD  · NVIDIA NIM · Nemotron 3 Super 120B"))
    if keys.get("opencode_go"):
        choices.append(("opencode-go", "CLOUD  · OpenCode Go · kimi-k3"))

    choices.append(("auto", "SMART  · Auto route — let Sensei pick the best lane"))
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for value, label in choices:
        if value not in seen:
            seen.add(value)
            unique.append((value, label))
    return unique


def _choose_model(keys: dict) -> str:
    """Ask for the default model. Returns 'auto' for smart routing."""
    choices = _model_choices(keys)
    _print("\nPick a default model:")
    for i, (_value, label) in enumerate(choices, 1):
        print(f"  {i}. {label}")
    print("  0. Auto route — let Sensei choose the best lane")
    while True:
        try:
            raw = _input("Model [1]: ").strip()
        except (KeyboardInterrupt, EOFError):
            return "auto"
        if raw.lower() in ("0", "auto", "smart"):
            return "auto"
        if raw.isdigit() and 1 <= int(raw) <= len(choices):
            return choices[int(raw) - 1][0]
        _print(f"  ? Enter a number 1-{len(choices)} or 0 for auto.")


def _write_model(model: str) -> None:
    """Persist the default model. Empty means smart routing, matching master_ai."""
    value = (
        "" if model.strip().lower() in ("auto", "smart", "default") else model.strip()
    )
    try:
        MODEL_FILE.write_text(value + ("\n" if value else ""))
        os.chmod(MODEL_FILE, 0o600)
    except OSError as e:
        _print(
            f"  {C['red']}✗ Could not save default model to {MODEL_FILE}: {e}{C['reset']}"
        )
        raise


def _show_tour() -> None:
    """The three first commands a new user should try after setup."""
    _print(f"\n{C['bold']}Three lines to try:{C['reset']}")
    _print("  /help    — overview, shortcuts, and every command")
    _print("  /theme   — change the look")
    _print("  /agents  — see what sub-agents are doing")


def _run_plain_setup() -> dict:
    """Plain terminal setup: provider -> hidden key -> default model -> tour."""
    _print(f"\n{C['bold']}Plain first-run setup{C['reset']}")
    _print("Pick a provider, paste or skip a key, choose a default model.")
    keys = _load_keys()

    provider = _choose_provider(keys)
    if provider is not None:
        keys = _setup_provider_key(keys, provider)

    if not bool(keys) and not _ollama_has_models():
        _print(
            f"\n{C['yellow']}No model lane yet. You can add one later with: "
            f"master-ai --setup{C['reset']}"
        )
        return keys

    model = _choose_model(keys)
    _write_model(model)
    _write_keys(keys)
    _print(
        f"  {C['green']}✓ Default model: {C['bold']}"
        f"{'smart routing' if model.lower() in ('auto', 'smart') else model}{C['reset']}"
    )
    _show_tour()
    SETUP_DONE_FILE.touch()
    return keys


def _github_models_chat(messages: list[dict], token: str) -> str | None:
    """Single-shot chat to GitHub Models. Returns assistant content or None."""
    payload = {
        "model": GITHUB_MODELS_DEFAULT_MODEL,
        "messages": messages,
        "max_tokens": 1024,
        "temperature": 0.7,
    }
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        GITHUB_MODELS_ENDPOINT,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read())
            return result["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        _print(f"{C['red']}✗ GitHub Models HTTP {e.code}: {body}{C['reset']}")
        return None
    except Exception as e:
        _print(f"{C['red']}✗ GitHub Models error: {e}{C['reset']}")
        return None


def _manual_key_collection(keys: dict) -> dict:
    _print(
        f"\n{C['bold']}Provider setup — paste any key, it's auto-detected.{C['reset']}"
    )
    _print(f"{C['dim']}Recognizes: " + ", ".join(PROVIDERS) + f"{C['reset']}")
    _print(f"{C['dim']}Enter with nothing to finish.{C['reset']}\n")
    for pid in PROVIDERS:
        if keys.get(PROVIDERS[pid]["key_name"]):
            _print(f"{C['green']}  ✓ {pid} already configured{C['reset']}")
    while True:
        try:
            key = getpass.getpass("  Paste a key (hidden, Enter to finish): ").strip()
        except (KeyboardInterrupt, EOFError):
            _print(f"\n{C['yellow']}  Finished key entry.{C['reset']}")
            break
        if not key:
            break
        provider = _detect_provider(key)
        if not provider:
            _print(
                f"{C['yellow']}  ? couldn't identify this key's provider from its prefix — skipped{C['reset']}"
            )
            _print(
                f"{C['dim']}  Next step: check the key prefix matches a known provider"
                f" (sk-or-v1-, gsk_, AIzaSy, sk-ant-, etc.) or paste it manually later.{C['reset']}"
            )
            continue
        keys[provider] = key
        label = PROVIDERS.get(provider, {}).get("label", provider)
        _print(f"{C['green']}  ✓ {provider} — {label}{C['reset']}")
    return keys


def _setup_openrouter(keys: dict) -> dict:
    """OpenRouter is the primary free-tier cloud lane — ask for it explicitly."""
    if keys.get("openrouter"):
        _print(f"{C['green']}  ✓ OpenRouter already configured{C['reset']}")
        return keys
    _print(
        f"\n{C['bold']}OpenRouter setup (recommended free-tier cloud lane){C['reset']}"
    )
    _print(
        f"{C['dim']}Get a free key at https://openrouter.ai/settings/keys{C['reset']}"
    )
    try:
        key = getpass.getpass(
            "  Paste OpenRouter API key (hidden, Enter to skip): "
        ).strip()
    except (KeyboardInterrupt, EOFError):
        _print(
            f"\n{C['yellow']}  Skipped OpenRouter. Run 'master-ai --setup' later to add it.{C['reset']}"
        )
        return keys
    if key and key.startswith("sk-or-v1-"):
        keys["openrouter"] = key
        _print(f"{C['green']}  ✓ OpenRouter added{C['reset']}")
    elif key:
        _print(
            f"{C['yellow']}  ? key doesn't look like sk-or-v1- — saved anyway."
            f" If it doesn't work, get a new key at https://openrouter.ai/settings/keys{C['reset']}"
        )
        keys["openrouter"] = key
    else:
        _print(
            f"{C['dim']}Skipping OpenRouter — you can add a key later with: master-ai --setup{C['reset']}"
        )
    return keys


def _setup_telegram(keys: dict) -> dict:
    """Telegram outbound messaging setup."""
    _print(f"\n{C['bold']}Telegram bot setup (optional){C['reset']}")
    _print(f"{C['dim']}1. Message @BotFather on Telegram and create a bot.{C['reset']}")
    _print(
        f"{C['dim']}2. Send your new bot one message so it can message you back.{C['reset']}"
    )
    _print(f"{C['dim']}3. Paste the bot token BotFather gives you.{C['reset']}")
    try:
        token = getpass.getpass("  Bot token (hidden, Enter to skip): ").strip()
    except (KeyboardInterrupt, EOFError):
        _print(
            f"\n{C['yellow']}  Skipped Telegram. Run 'master-ai --setup' later to add it.{C['reset']}"
        )
        return keys
    if token:
        if not token.count(":") == 1 or not token.split(":")[0].isdigit():
            _print(
                f"{C['yellow']}  ? token usually looks like 123456:ABC..."
                f" — saved anyway, but it may not work. Get a fresh token from @BotFather.{C['reset']}"
            )
        keys["telegram"] = token
        _print(f"{C['green']}  ✓ Telegram bot token added{C['reset']}")
        try:
            chat_id = _input("  Default chat ID (Enter to skip): ").strip()
        except (KeyboardInterrupt, EOFError):
            _print(
                f"\n{C['yellow']}  Skipped chat ID. You can set it per message later.{C['reset']}"
            )
            return keys
        if chat_id:
            keys["telegram_chat_id"] = chat_id
            _print(
                f"{C['green']}  ✓ Default chat ID added — override per message if needed{C['reset']}"
            )
    return keys


def _interactive_github_setup(token: str) -> dict:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    keys = _load_keys()

    _print(f"{C['bold']}  Starting temporary GitHub Models setup chat.{C['reset']}")
    _print(
        f"{C['dim']}  Type your question, 'save' to write keys, or 'done' to finish.{C['reset']}\n"
    )

    # First assistant turn
    intro = (
        "Hi! I'm your temporary setup assistant.\n\n"
        "Tell me what you want to use Master AI for, or ask me to walk you through:\n"
        "  1) Installing Ollama + a local model\n"
        "  2) Which free cloud keys are worth adding\n"
        "  3) How hybrid routing decides local vs cloud\n\n"
        "Type 'save' whenever you're ready to save your keys, or 'done' to finish setup."
    )
    _print(f"{C['green']}Assistant:{C['reset']} {intro}\n")

    while True:
        try:
            user_text = _input(f"{C['bold']}You:{C['reset']} ")
        except (EOFError, KeyboardInterrupt):
            _print(f"\n{C['yellow']}Setup interrupted. Exiting.{C['reset']}")
            sys.exit(130)

        lower = user_text.lower()
        if lower == "save":
            keys = _setup_openrouter(keys)
            keys = _setup_telegram(keys)
            keys = _manual_key_collection(keys)
            _write_keys(keys)
            _print(f"{C['green']}✓ Saved to {KEYS_FILE} (chmod 600).{C['reset']}")
            continue
        if lower in ("done", "finish", "quit", "exit"):
            _print(
                f"\n{C['green']}✓ Setup complete. Disconnecting GitHub AI.{C['reset']}"
            )
            break

        messages.append({"role": "user", "content": user_text})
        reply = _github_models_chat(messages, token)
        if reply is None:
            _print(
                f"{C['yellow']}GitHub Models is not answering. Falling back to manual key entry.{C['reset']}"
            )
            keys = _setup_openrouter(keys)
            keys = _setup_telegram(keys)
            keys = _manual_key_collection(keys)
            _write_keys(keys)
            break
        messages.append({"role": "assistant", "content": reply})
        _print(f"\n{C['green']}Assistant:{C['reset']} {reply}\n")

    _print(f"\n{C['cyan']}🔌 GitHub AI disconnected.{C['reset']}")
    SETUP_DONE_FILE.touch()
    return keys


PROFILE_FILE = Path.home() / ".master_ai_profile.json"


def _setup_operator_profile() -> None:
    """Collect the operator's name/email into ~/.master_ai_profile.json.

    Added 2026-09-29. `master_ai._operator_identity()` builds the outbound HTTP
    User-Agent from this file, and `master_ai._default_location()` already read
    `personal.city` / `personal.state` from it. Until now nothing in the setup
    path ever wrote it, so on a clean install the agent identified itself to
    every third-party API as a bare "MasterAI/1.8" with no operator attached.

    Only the two fields the agent actually reads are asked for. Optional at
    every prompt: a blank answer, a Ctrl-C, or a read-only home all leave the
    file absent, and every consumer already degrades cleanly when it is.
    """
    if PROFILE_FILE.exists():
        return
    try:
        _print(
            f"\n{C['bold']}One quick thing — how should the agent address you?{C['reset']}"
        )
        _print("This goes into the User-Agent header the agent sends to search")
        _print("and model APIs, and into prompts that need your project context.")
        _print("Press Enter to skip — everything works fine without it.\n")
        first = _input("  First name: ")
        if not first:
            _print(
                f"  {C['cyan']}Skipped. Run 'master-ai --setup' later to add it.{C['reset']}"
            )
            return
        email = _input("  Email (optional, used only for that header): ")
        personal: dict = {"first_name": first.strip()}
        if email.strip():
            personal["email"] = email.strip()
        PROFILE_FILE.write_text(
            json.dumps(
                {
                    "_note": "Operator profile for Master AI. Written by the "
                    "first-run wizard. Edit or delete freely.",
                    "_schema": "v2",
                    "personal": personal,
                },
                indent=2,
            )
            + "\n"
        )
        try:
            PROFILE_FILE.chmod(0o600)
        except OSError:
            pass
        _print(f"  {C['green']}✓{C['reset']} Saved to {PROFILE_FILE}")
    except (KeyboardInterrupt, EOFError):
        _print(f"\n  {C['cyan']}Skipped.{C['reset']}")
    except OSError as e:
        _print(f"  {C['cyan']}Could not write profile ({e}); continuing.{C['reset']}")


def _run_manual_setup() -> dict:
    _print(f"\n{C['bold']}Manual setup mode.{C['reset']}")
    _print("You can re-run this anytime with: master-ai --setup\n")
    keys = _load_keys()
    keys = _setup_openrouter(keys)
    keys = _setup_telegram(keys)
    keys = _manual_key_collection(keys)
    _write_keys(keys)
    _setup_operator_profile()
    SETUP_DONE_FILE.touch()
    _print(
        f"\n{C['green']}✓ Manual setup saved.{C['reset']} {C['cyan']}No GitHub AI was used.{C['reset']}"
    )
    return keys


def first_run_needed() -> bool:
    """True until both keys and a default model exist.

    A missing model file means the user never picked a default; a missing
    keys file means there is no lane. Either one is enough to run setup.
    """
    if os.environ.get("MCLI_SKIP_SETUP") in ("1", "true", "yes"):
        return False
    return not (KEYS_FILE.exists() and MODEL_FILE.exists())


def run_setup_if_first_run() -> None:
    """Entry point called by the startup gate before the lane check."""
    if not first_run_needed():
        return

    _clear_screen()
    _print(SPLASH)
    _print(
        f"{C['bold']}Welcome. Let's get you configured in under two minutes.{C['reset']}\n"
    )

    keys = _run_plain_setup()

    # Reload globals in master_ai if it has already imported
    try:
        import master_ai

        master_ai.KEYS = _load_keys()
        # Pick up the model we just wrote; master_ai reads that file at import.
        master_ai._load_active_from_gate()
    except Exception:
        pass


def run_setup_explicit() -> None:
    """Entry point for `master-ai --setup`."""
    _clear_screen()
    _print(SPLASH)
    _print(f"{C['bold']}  Re-running setup wizard.{C['reset']}\n")

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    use_github = _yes_no(
        "Use GitHub Models assistant for interactive setup?", default_no=False
    )
    if use_github:
        if not token:
            try:
                token = getpass.getpass("Paste GitHub token (hidden): ").strip()
            except (KeyboardInterrupt, EOFError):
                _print(
                    f"\n{C['yellow']}Skipped GitHub token. Using manual setup.{C['reset']}"
                )
                token = ""
        if token:
            _interactive_github_setup(token)
        else:
            _run_manual_setup()
    else:
        _run_manual_setup()

    try:
        import master_ai

        master_ai.KEYS = _load_keys()
    except Exception:
        pass
    _print(f"\n{C['green']}✓ Setup finished. Run `master-ai` to start.{C['reset']}")


def _print_usage() -> None:
    """Usage text for direct script invocation."""
    print("setup_wizard.py — interactive first-run setup for Master AI.")
    print("Normally launched with:  master-ai --setup")
    print("First run picks a provider, a hidden key, and a default model, then")
    print("shows the /help, /theme, and /agents tour.")
    print("Collects hidden API keys, an optional Telegram token, and operator profile.")
    print("Writes ~/.master_ai_keys (mode 0600) and ~/.master_ai_active_model.")
    print("Env override: MCLI_SKIP_SETUP=1 bypasses the wizard entirely.")


if __name__ == "__main__":
    if "--help" in sys.argv or "-h" in sys.argv:
        _print_usage()
        sys.exit(0)
    run_setup_explicit()
