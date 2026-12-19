"""Provider registry: find a key, ask the provider for its models, store them.

The registry is deliberately small and stdlib-only. It holds no key values —
only the key *name* — so a backup or a crash log cannot leak a secret.

Flow (plain English, no command syntax):
  1. find the key by provider name / key name / value shape, or the file the
     person named;
  2. call the provider's free GET /models;
  3. register every model it returns, with chat vs ASR/TTS type and a label;
  4. write ~/.master_ai_providers.json, which the picker and router read.

The same code works for any provider in PROVIDER_TABLE. Unknown providers
return ``needs_provider`` rather than guessing.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

HIDDEN = "[key hidden]"
REGISTRY_ENV = "MASTER_AI_PROVIDERS_JSON"
KEYCHAIN_ENV = "MASTER_AI_KEYS_FILE"

# name -> provider metadata. Add a provider here once; the picker/router read
# the registry, so a new provider does not need a source edit.
PROVIDER_TABLE: dict[str, dict[str, Any]] = {
    "mimo": {
        "name": "mimo",
        "display_name": "MiMo (Token Plan)",
        "key_env": "MIMO_TOKENPLAN_API_KEY",
        "base_url": "https://token-plan-sgp.xiaomimimo.com/v1",
        "token_plan_base_url": "https://token-plan-sgp.xiaomimimo.com/v1",
        "default_models": [
            "mimo-v2.6-flash",
            "mimo-v2.6-pro",
            "mimo-v2.6-pro-ultraspeed",
            "mimo-v2.5-asr",
            "mimo-v2.5-tts",
            "mimo-v2.5-tts-voiceclone",
            "mimo-v2.5-tts-voicedesign",
        ],
    },
    "mimo-paygo": {
        "name": "mimo-paygo",
        "display_name": "MiMo (Pay-As-You-Go)",
        "key_env": "MIMO_API_KEY",
        "base_url": "https://api.xiaomimimo.com/v1",
        "token_plan_base_url": "https://token-plan-sgp.xiaomimimo.com/v1",
        "default_models": [
            "mimo-v2.6-flash",
            "mimo-v2.6-pro",
            "mimo-v2.6-pro-ultraspeed",
            "mimo-v2.5-asr",
            "mimo-v2.5-tts",
            "mimo-v2.5-tts-voiceclone",
            "mimo-v2.5-tts-voicedesign",
        ],
    },
    "venice": {
        "name": "venice",
        "display_name": "Venice",
        "key_env": "VENICE_API_KEY",
        "base_url": "https://api.venice.ai/api/v1",
    },
    "openrouter": {
        "name": "openrouter",
        "display_name": "OpenRouter",
        "key_env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
    },
    "nvidia": {
        "name": "nvidia",
        "display_name": "NVIDIA NIM",
        "key_env": "NVIDIA_API_KEY",
        "base_url": "https://integrate.api.nvidia.com/v1",
    },
    "groq": {
        "name": "groq",
        "display_name": "Groq",
        "key_env": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1",
    },
    "cerebras": {
        "name": "cerebras",
        "display_name": "Cerebras",
        "key_env": "CEREBRAS_API_KEY",
        "base_url": "https://api.cerebras.ai/v1",
    },
    "qwen": {
        "name": "qwen",
        "display_name": "Qwen (Token Plan)",
        "key_env": "QWEN_TOKENPLAN_API_KEY",
        "base_url": "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
    },
    "poolside": {
        "name": "poolside",
        "display_name": "Poolside",
        "key_env": "POOLSIDE_API_KEY",
        "base_url": "https://inference.poolside.ai/v1",
    },
    "meta": {
        "name": "meta",
        "display_name": "Meta Muse",
        "key_env": "MODEL_API_KEY",
        "base_url": "https://api.meta.ai/v1",
    },
    "opencode-go": {
        "name": "opencode-go",
        "display_name": "OpenCode Go",
        "key_env": "OPENCODE_API_KEY",
        "base_url": "https://opencode.ai/zen/go/v1",
    },
}

_PROVIDER_ALIASES = {
    "mimo": "mimo",
    "xiaomi": "mimo",
    "mimo-xiaomi": "mimo",
    "mimo-paygo": "mimo-paygo",
    "mimo_paygo": "mimo-paygo",
    "mimo-token-plan": "mimo",
    "mimo_token_plan": "mimo",
    "venice": "venice",
    "openrouter": "openrouter",
    "nvidia": "nvidia",
    "nim": "nvidia",
    "groq": "groq",
    "cerebras": "cerebras",
    "qwen": "qwen",
    "qwen-token-plan": "qwen",
    "poolside": "poolside",
    "meta": "meta",
    "muse": "meta",
    "opencode-go": "opencode-go",
    "opencode_go": "opencode-go",
}

_KEY_SHAPE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:sk|tp|gsk|xai|hf|ghp|gho|nvapi|pplx|oc|rk|pk)[-_][A-Za-z0-9][A-Za-z0-9._-]{15,}"
)
_ASSIGNED_RE = re.compile(
    r"(?i)(\b[A-Z0-9_]*(?:API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD)[A-Z0-9_]*\b\s*[=:]\s*[\"']?)([^\s\"']+)"
)
_SECRET_FIELD_RE = re.compile(
    r"(?i)(^|_)(api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|client[_-]?secret)($|_)"
)


def _home() -> Path:
    return Path.home()


def registry_path() -> Path:
    return Path(os.environ.get(REGISTRY_ENV) or (_home() / ".master_ai_providers.json"))


def keychain_path() -> Path:
    return Path(os.environ.get(KEYCHAIN_ENV) or (_home() / ".master_ai_keys"))


def _normalise_provider(name: str) -> str | None:
    key = re.sub(r"[\s_]+", "-", str(name or "").strip().lower())
    return _PROVIDER_ALIASES.get(key)


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _read_keychain(path: Path) -> list[tuple[str, str]]:
    """Return (name, value) pairs without printing them."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = _strip_quotes(value)
        if name and value:
            out.append((name, value))
    return out


def _read_keychain_real(path: Path) -> Path:
    try:
        return Path(os.path.realpath(path))
    except OSError:
        return path


def _key_env_for(provider: str) -> str | None:
    entry = PROVIDER_TABLE.get(provider)
    return entry.get("key_env") if entry else None


def _keychain_key(name: str, path: Path) -> str | None:
    for key_name, value in _read_keychain(path):
        if key_name == name:
            return value
    return None


def _env_key(name: str, env: Mapping[str, str] | None = None) -> str | None:
    source = os.environ if env is None else env
    return source.get(name) or None


def _find_key_by_name(
    provider: str,
    keychain: Path,
    env: Mapping[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Return (key, key_name) for a provider, or (None, None).

    MiMo defaults to the Token Plan key when it exists; the pay-as-you-go
    key is the fallback. The two lanes have different base URLs.
    """
    env_name = _key_env_for(provider)
    names = [env_name] if env_name else []
    if provider == "mimo":
        # Plan first, pay-as-you-go second.
        names = ["MIMO_TOKENPLAN_API_KEY", "MIMO_API_KEY"]
    elif provider == "mimo-paygo":
        names = ["MIMO_API_KEY"]
    for name in names:
        if not name:
            continue
        value = _keychain_key(name, keychain) or _env_key(name, env)
        if value:
            return value, name
    # A provider named by its key variable (e.g. "MIMO_API_KEY").
    wanted = provider.strip().upper()
    for key_name, value in _read_keychain(keychain):
        if key_name.upper() == wanted:
            return value, key_name
    # Unique alias match: the key name contains the provider token.
    token = provider.replace("-", "").upper()
    matches = [
        (value, key_name)
        for key_name, value in _read_keychain(keychain)
        if token and token in key_name.upper()
    ]
    if len(matches) == 1:
        return matches[0]
    return None, None


def _find_key_in_file(
    path: Path,
    provider: str,
    env: Mapping[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Read a key file and find the provider's key, or a unique key by shape."""
    pairs = _read_keychain(path)
    env_name = _key_env_for(provider)
    names = [env_name] if env_name else []
    if provider == "mimo":
        names = ["MIMO_TOKENPLAN_API_KEY", "MIMO_API_KEY"]
    elif provider == "mimo-paygo":
        names = ["MIMO_API_KEY"]
    for name in names:
        if not name:
            continue
        for key_name, value in pairs:
            if key_name == name:
                return value, key_name
    wanted = provider.strip().upper()
    for key_name, value in pairs:
        if key_name.upper() == wanted:
            return value, key_name
    matches = [
        (value, key_name)
        for key_name, value in pairs
        if _SECRET_FIELD_RE.search(key_name)
    ]
    if len(matches) == 1:
        return matches[0]
    # Value shape is only a fallback when exactly one key is present.
    if len(pairs) == 1:
        return pairs[0]
    return None, None


def _key_is_usable(key: str | None) -> bool:
    if not key:
        return False
    if any(ord(c) > 127 for c in key):
        return False
    if key.startswith(("<", "[", "«", "REDACTED", "redacted")):
        return False
    return True


def extract_key_from_text(text: str) -> str | None:
    """Return the first key-shaped value in *text*, or None.

    The value is returned to the caller, never printed by this module.
    """
    if not text:
        return None
    match = _KEY_SHAPE_RE.search(text)
    if match:
        return match.group(0)
    match = _ASSIGNED_RE.search(text)
    if match:
        return _strip_quotes(match.group(2))
    return None


def detect_provider(text: str) -> str | None:
    """Recognise a provider from plain words. Returns a canonical name."""
    low = (text or "").lower()
    # Longest aliases first so "mimo-xiaomi" does not split awkwardly.
    for alias in sorted(_PROVIDER_ALIASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return _PROVIDER_ALIASES[alias]
    # A bare key shape implies the provider it belongs to.
    key = extract_key_from_text(text)
    if key:
        # Only shapes that belong to exactly one provider. A bare "sk-" is
        # shared by OpenRouter, Anthropic, OpenAI and MiMo, so it is not a clue.
        if key.startswith("tp-"):
            return "mimo"
        if key.startswith("sk-or-"):
            return "openrouter"
        if key.startswith("nvapi-"):
            return "nvidia"
        if key.startswith("gsk_"):
            return "groq"
    return None


def _base_url_for(provider: str, key: str | None, override: str | None = None) -> str:
    if override:
        return override.rstrip("/")
    entry = PROVIDER_TABLE.get(provider, {})
    if provider == "mimo":
        if key and key.startswith("tp-"):
            return entry.get("token_plan_base_url", entry["base_url"]).rstrip("/")
        if key:
            # A pay-as-you-go (sk-) key only answers on api.xiaomimimo.com;
            # the Token Plan address rejects it with 401.
            return PROVIDER_TABLE["mimo-paygo"]["base_url"].rstrip("/")
        return entry.get("base_url", "").rstrip("/")
    if provider == "mimo-paygo":
        # The pay-as-you-go lane only answers on api.xiaomimimo.com; a tp-
        # key sent there gets 401, so keep the lanes separate.
        return entry.get("base_url", "").rstrip("/")
    return entry.get("base_url", "").rstrip("/")


def _models_url(provider: str, base: str) -> str:
    return f"{base}/models"


def _classify_model(provider: str, model_id: str) -> str:
    """Return chat/asr/tts for a model id."""
    low = model_id.lower()
    if provider == "mimo":
        if "asr" in low:
            return "asr"
        if "tts" in low:
            return "tts"
        return "chat"
    # Generic providers: speech ids are a guess, but only when the id says so.
    # Groq (and similar) list speech and safety models with no type field, so
    # the well-known families are recognised by name: Whisper = speech-to-text,
    # Orpheus/PlayAI = text-to-speech, guard/safeguard = moderation (not chat).
    if "whisper" in low or "asr" in low or "speech-to-text" in low or "stt" in low:
        return "asr"
    if "orpheus" in low or "playai" in low or "tts" in low or "text-to-speech" in low:
        return "tts"
    if "guard" in low or "moderation" in low:
        return "other"
    return "chat"


def _model_label(provider: str, model_id: str, mtype: str) -> str:
    low = model_id.lower()
    if provider == "mimo":
        if "ultraspeed" in low:
            return (
                "MiMo UltraSpeed — Pro at 20x speed, about 10x cost, not on Token Plan"
            )
        if "mimo-v2.6-pro" in low:
            return "MiMo Pro — planning and hard fixes"
        if "mimo-v2.6-flash" in low:
            return "MiMo Flash — cheap and fast, default"
        if "asr" in low:
            return "MiMo ASR — speech to text"
        if "tts-voiceclone" in low:
            return "MiMo TTS Voice Cloning — clone a voice"
        if "tts-voicedesign" in low:
            return "MiMo TTS Voice Design — design a voice"
        if "tts" in low:
            return "MiMo TTS — text to speech"
    if mtype == "asr":
        return f"{model_id} — speech to text"
    if mtype == "tts":
        return f"{model_id} — text to speech"
    return model_id


def _model_hint(provider: str, model_id: str, mtype: str) -> str:
    low = model_id.lower()
    if provider == "mimo":
        if "ultraspeed" in low:
            return "⚡ 20x speed, ~10x cost, not on Token Plan"
        if "mimo-v2.6-pro" in low:
            return "🧠 planning and hard fixes"
        if "mimo-v2.6-flash" in low:
            return "⚡ cheap and fast, default"
        if mtype == "asr":
            return "🎙 speech to text"
        if mtype == "tts":
            return "🔊 text to speech"
    if mtype == "asr":
        return "🎙 speech to text"
    if mtype == "tts":
        return "🔊 text to speech"
    return "💰"


def _model_pin(provider: str, model_id: str) -> str:
    if provider == "mimo":
        if model_id == "mimo-v2.6-flash":
            return "mimo-flash"
        if model_id == "mimo-v2.6-pro":
            return "mimo-pro"
        if model_id == "mimo-v2.6-pro-ultraspeed":
            return "mimo-ultraspeed"
    return f"{provider}::{model_id}"


def _parse_models(provider: str, payload: Any) -> list[dict[str, str]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    models: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or item.get("name") or "").strip()
        if not model_id:
            continue
        mtype = _classify_model(provider, model_id)
        stated = str(item.get("type") or "").strip().lower()
        if stated:
            # Providers such as Venice list image/video/music models beside text
            # ones and say which is which; trust that over a guess from the id.
            mtype = {
                "text": "chat",
                "chat": "chat",
                "language": "chat",
                "llm": "chat",
                "tts": "tts",
                "speech": "tts",
                "asr": "asr",
                "transcription": "asr",
            }.get(stated, "other")
        models.append(
            {
                "id": model_id,
                "type": mtype,
                "label": _model_label(provider, model_id, mtype),
                "hint": _model_hint(provider, model_id, mtype),
            }
        )
    return models


def _http_json(
    url: str,
    key: str | None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
) -> tuple[int | None, Any, str]:
    """GET JSON; return (status, body, error). Never includes the key."""
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    # Groq's edge (Cloudflare error 1010) refuses Python's default
    # "Python-urllib" User-Agent with HTTP 403 even for a valid key.
    headers = {"User-Agent": "master-ai/1.0", **headers}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.getcode(), json.loads(raw or b"{}"), ""
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except Exception:
            body = {}
        return e.code, body, f"HTTP {e.code}"
    except Exception as e:
        return None, None, type(e).__name__


def _backup_keychain(real: Path) -> Path | None:
    if not real.exists():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = real.with_name(f"{real.name}.bak.meta.{stamp}")
    try:
        shutil.copy2(real, backup)
        return backup
    except OSError:
        return None


def _write_keychain(real: Path, lines: Iterable[str]) -> None:
    """Update the keychain in place, preserving a symlink and restoring 0400.

    Never write a temp file and os.replace() over ~/.master_ai_keys: that
    would replace the symlink itself and orphan every other consumer.
    """
    real = _read_keychain_real(real)
    existed = real.exists()
    if existed:
        _backup_keychain(real)
        os.chmod(real, 0o600)
    try:
        text = "\n".join(lines).rstrip() + "\n"
        with open(real, "w", encoding="utf-8") as fh:
            fh.write(text)
    finally:
        try:
            os.chmod(real, 0o400)
        except OSError:
            pass


def _upsert_key(text: str, key_name: str, value: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    replaced = False
    for line in lines:
        if line.strip().startswith("#") or "=" not in line:
            out.append(line)
            continue
        name = line.split("=", 1)[0].strip()
        if name == key_name:
            out.append(f"{key_name}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{key_name}={value}")
    return "\n".join(out).rstrip() + "\n"


def _load_registry_file(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("providers"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "providers": []}


def save_registry(record: dict[str, Any], path: Path | None = None) -> None:
    path = path or registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def get_provider_record(
    provider: str, path: Path | None = None
) -> dict[str, Any] | None:
    path = path or registry_path()
    record = _load_registry_file(path)
    for item in record.get("providers", []):
        if item.get("name") == provider:
            return item
    return None


def load_providers(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or registry_path()
    return list(_load_registry_file(path).get("providers", []))


def _default_mimo_models() -> list[dict[str, str]]:
    # Used only when /models is unavailable; never when the provider returns
    # an explicit list (the job requires every returned model).
    out = []
    for model_id in PROVIDER_TABLE["mimo"]["default_models"]:
        mtype = _classify_model("mimo", model_id)
        out.append(
            {
                "id": model_id,
                "type": mtype,
                "label": _model_label("mimo", model_id, mtype),
                "hint": _model_hint("mimo", model_id, mtype),
            }
        )
    return out


def configure_provider(
    provider: str,
    key: str | None = None,
    key_source: str | Path | None = None,
    keychain: str | Path | None = None,
    registry: str | Path | None = None,
    base_url: str | None = None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
    allow_overwrite: bool = False,
) -> dict[str, Any]:
    """Find a key, verify it with /models, and register every model.

    Returns a JSON-safe dict. It never includes the key value.
    """
    canonical = _normalise_provider(provider)
    if not canonical:
        return {
            "status": "needs_provider",
            "message": "Which provider? Name it (for example MiMo or Venice).",
        }
    key_path = _read_keychain_real(Path(keychain or keychain_path() or ""))
    registry_file = Path(registry or registry_path() or "")
    env_source = os.environ if env is None else env

    found_key: str | None = None
    found_name: str | None = None
    if key:
        found_key = key
        found_name = _key_env_for(canonical) or f"{canonical.upper()}_API_KEY"
    elif key_source:
        source = Path(key_source).expanduser()
        if source.exists():
            found_key, found_name = _find_key_in_file(source, canonical, env_source)
        else:
            return {
                "status": "needs_key",
                "message": f"I couldn't read that file: {source}",
            }
    else:
        found_key, found_name = _find_key_by_name(canonical, key_path, env_source)
        if not found_key:
            # Last resort: one key in the keychain and the provider is MiMo.
            if canonical == "mimo":
                pairs = _read_keychain(key_path)
                if len(pairs) == 1:
                    found_key, found_name = pairs[0]

    if found_key is None or not _key_is_usable(found_key):
        return {
            "status": "needs_key",
            "message": f"I don't have a usable {canonical.upper()} key. "
            "Paste it or tell me the file that holds it.",
        }

    key_name = found_name or _key_env_for(canonical) or f"{canonical.upper()}_API_KEY"
    if canonical == "mimo" and found_key:
        # The key name follows the key kind, not just the provider label.
        key_name = (
            "MIMO_TOKENPLAN_API_KEY" if found_key.startswith("tp-") else "MIMO_API_KEY"
        )
    existing_value = _keychain_key(key_name, key_path)
    if existing_value and existing_value != found_key and not allow_overwrite:
        return {
            "status": "exists",
            "message": f"{key_name} is already set; I didn't overwrite it. "
            "Tell me if you want it replaced.",
            "key_name": key_name,
        }

    base = _base_url_for(canonical, found_key, base_url)
    models_url = _models_url(canonical, base)
    status_code, payload, error = _http_json(models_url, found_key, timeout=timeout)
    models: list[dict[str, str]] = []
    if status_code == 402:
        status = "no_balance"
        message = "No account balance; models are listed but not chat-ready."
    elif status_code != 200:
        status = "check_failed"
        message = f"Check failed ({error or status_code}); nothing registered."
    else:
        models = _parse_models(canonical, payload)
        if not models and canonical == "mimo":
            # The provider returned an empty/odd list: use its known catalog
            # rather than registering zero models silently.
            models = _default_mimo_models()
        status = "ok"
        message = ""  # worded below, once the display name and kinds are known

    record = {
        "name": canonical,
        "display_name": PROVIDER_TABLE.get(canonical, {}).get(
            "display_name", canonical
        ),
        "base_url": base,
        "key_name": key_name,
        "models": models,
        "status": status,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    # Persist the key first (it is the thing the provider check used), then
    # the registry. If the registry write fails, the key is still usable.
    if existing_value != found_key:
        current = (
            key_path.read_text(encoding="utf-8", errors="replace")
            if key_path.exists()
            else ""
        )
        updated = _upsert_key(current, key_name, found_key)
        _write_keychain(key_path, updated.splitlines())
    try:
        old = _load_registry_file(registry_file)
        providers = [p for p in old.get("providers", []) if p.get("name") != canonical]
        providers.append(record)
        save_registry(
            {
                "version": 1,
                "providers": sorted(providers, key=lambda p: p.get("name", "")),
            },
            registry_file,
        )
    except Exception as e:
        return {
            "status": "saved_registry_failed",
            "key_name": key_name,
            "message": f"Key saved, but the provider registry could not be written: {type(e).__name__}",
            "models_count": len(models),
        }

    chat = sum(1 for m in models if m.get("type") == "chat")
    speech = sum(1 for m in models if m.get("type") in ("asr", "tts"))
    other = len(models) - chat - speech
    if status == "ok":
        shown = record["display_name"]
        message = (
            f"{shown}: key saved, check passed. {chat} chat models are in the picker"
        )
        if speech:
            message += f", {speech} speech models are in the voice settings"
        if other:
            message += (
                f", {other} image/video/other models are kept out of the chat picker"
            )
        message += "."
    elif status == "no_balance":
        message = f"{record['display_name']}: key saved. " + message
    if key_name.startswith("MIMO_TOKENPLAN_API_KEY"):
        message += " Token Plan keys are for coding tools only."
    return {
        "status": status,
        "provider": canonical,
        "key_name": key_name,
        "models_count": len(models),
        "chat_models": chat,
        "speech_models": speech,
        "other_models": other,
        "message": message,
        "base_url": base,
    }


def configure_from_text(
    text: str,
    keychain: str | Path | None = None,
    registry: str | Path | None = None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
    base_urls: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Handle 'configure my MiMo key' / 'go find the key and configure it'."""
    provider = detect_provider(text)
    key = extract_key_from_text(text)
    key_source: str | Path | None = None
    if key is None:
        match = re.search(r"file\s+([^\s\"']+)", text, re.I)
        if match:
            key_source = match.group(1).strip("\"'")
    if provider is None and key is None and _asks_to_find_keys(text):
        return configure_discovered(
            keychain=keychain, registry=registry, timeout=timeout, env=env
        )
    if provider is None:
        return {
            "status": "needs_provider",
            "message": "Which provider is that key for? Name it (MiMo, Venice, ...).",
        }
    override = (base_urls or {}).get(provider)
    return configure_provider(
        provider,
        key=key,
        key_source=key_source,
        keychain=keychain,
        registry=registry,
        base_url=override,
        timeout=timeout,
        env=env,
    )


def refresh_provider(
    provider: str,
    keychain: str | Path | None = None,
    registry: str | Path | None = None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Re-fetch one provider's model list and update the registry."""
    canonical = _normalise_provider(provider)
    if not canonical:
        return {"status": "needs_provider", "message": "Which provider?"}
    path = Path(registry or registry_path() or "")
    record = get_provider_record(canonical, path)
    if not record:
        return {
            "status": "not_registered",
            "message": "That provider is not registered yet.",
        }
    key_name = str(record.get("key_name") or _key_env_for(canonical) or "")
    key = _keychain_key(
        key_name, _read_keychain_real(Path(keychain or keychain_path() or ""))
    )
    if not key:
        key = _env_key(key_name, env)
    if not _key_is_usable(key):
        return {"status": "needs_key", "message": f"No usable {key_name} key."}
    base = str(record.get("base_url") or "").rstrip("/")
    if not base:
        return {"status": "not_registered", "message": "No base URL stored."}
    status_code, payload, error = _http_json(
        _models_url(canonical, base), key, timeout=timeout
    )
    if status_code == 402:
        record["status"] = "no_balance"
        message = "No account balance; models kept, chat not ready."
    elif status_code != 200:
        record["status"] = "check_failed"
        message = f"Refresh failed ({error or status_code}); old model list kept."
    else:
        models = _parse_models(canonical, payload)
        if not models and canonical == "mimo":
            models = _default_mimo_models()
        record["models"] = models
        record["status"] = "ok"
        message = f"Refreshed. {len(models)} models."
    record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        old = _load_registry_file(path)
        providers = [p for p in old.get("providers", []) if p.get("name") != canonical]
        providers.append(record)
        save_registry(
            {
                "version": 1,
                "providers": sorted(providers, key=lambda p: p.get("name", "")),
            },
            path,
        )
    except Exception as e:
        return {
            "status": "registry_failed",
            "message": f"Registry write failed: {type(e).__name__}",
        }
    return {"status": record["status"], "provider": canonical, "message": message}


_REFRESH_RE = re.compile(
    r"(?i)\b(refresh|update)\b.{0,60}\b(providers?|model\s+list|models?)\b"
)


def looks_like_refresh_request(text: str) -> bool:
    """True when the person asks to refresh registered provider/model lists."""
    return bool(_REFRESH_RE.search(text or ""))


def refresh_all_providers(
    keychain: str | Path | None = None,
    registry: str | Path | None = None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Refresh every registered provider's model list and return a summary."""
    path = Path(registry or registry_path() or "")
    records = load_providers(path)
    if not records:
        return {
            "status": "nothing_new",
            "message": "No providers are registered yet. Say 'configure my "
            "<provider> key' and I'll add one.",
        }
    results = [
        refresh_provider(
            str(record.get("name") or ""),
            keychain=keychain,
            registry=path,
            timeout=timeout,
            env=env,
        )
        for record in records
        if record.get("name")
    ]
    failed = [r for r in results if r.get("status") not in ("ok", "no_balance")]
    if not failed:
        status = "ok"
        message = (
            "Refreshed "
            + str(len(results))
            + " provider(s): "
            + "; ".join(f"{r.get('provider')}: {r.get('message')}" for r in results)
            + "."
        )
    else:
        status = "partial"
        message = "Refresh finished with problems: " + "; ".join(
            f"{r.get('provider')}: {r.get('message')}" for r in failed
        )
    return {
        "status": status,
        "providers": [r.get("provider") for r in results],
        "message": message,
    }


def picker_models(
    provider: str, include_speech: bool = False, registry: str | Path | None = None
) -> list[tuple[str, str, str]]:
    """Return (pin, label, hint) rows for the picker."""
    canonical = _normalise_provider(provider)
    if not canonical:
        return []
    record = get_provider_record(canonical, Path(registry or registry_path() or ""))
    if not record:
        return []
    rows: list[tuple[str, str, str]] = []
    for model in record.get("models", []):
        mtype = model.get("type") or "chat"
        if mtype != "chat" and not include_speech:
            continue
        pin = _model_pin(canonical, str(model.get("id") or ""))
        label = str(model.get("label") or model.get("id") or pin)
        hint = str(model.get("hint") or "")
        rows.append((pin, label, hint))
    return rows


def voice_models(
    provider: str, registry: str | Path | None = None
) -> list[tuple[str, str, str]]:
    """ASR/TTS models for the voice settings, not the chat picker."""
    canonical = _normalise_provider(provider)
    if not canonical:
        return []
    record = get_provider_record(canonical, Path(registry or registry_path() or ""))
    if not record:
        return []
    rows = []
    for model in record.get("models", []):
        if model.get("type") not in ("asr", "tts"):
            continue
        pin = _model_pin(canonical, str(model.get("id") or ""))
        rows.append(
            (
                pin,
                str(model.get("label") or model.get("id")),
                str(model.get("hint") or ""),
            )
        )
    return rows


# ---------------------------------------------------------------- self-setup
_FIND_KEYS_RE = re.compile(
    r"(?i)\b(find|go find|look for|discover|scan|search)\b.{0,40}\b(keys?|providers?)\b"
    r"|\b(?:all|every)\b.{0,12}\bkeys\b"
)
_SETUP_VERB_RE = re.compile(
    r"(?i)\b(configure|configur|set ?up|setup|add|register|connect|wire|install|enable|refresh)\b"
)
_SETUP_NOUN_RE = re.compile(
    r"(?i)\b(key|keys|provider|providers|api|token plan|subscription)\b"
)
_QUESTION_START_RE = re.compile(
    r"(?i)^\s*(what|how|why|when|where|who|which|is|are|does|do|did|should)\b"
)
# A job that merely mentions "provider" or "key" must not be swallowed by
# the setup intent. These words mark ordinary task text, not a key request.
_SETUP_TASK_WORD_RE = re.compile(
    r"(?i)\b(screenshot|screenshots|test|tests|testing|box|boxes|file|files|"
    r"tick|ticked|progress)\b"
)
_SETUP_FIRST_PERSON_RE = re.compile(r"(?i)\b(my|me|mine)\b")


def _asks_to_find_keys(text: str) -> bool:
    return bool(_FIND_KEYS_RE.search(text or ""))


def looks_like_setup_request(text: str) -> bool:
    """True when the person is asking Sensei to set up a provider or key.

    Deliberately narrow: a setup verb plus a key/provider noun, and either a
    provider name, a pasted key, or a plain "find the key" ask. Questions that
    only talk about keys ("how do I configure my key?") do not trigger it.
    """
    if not text or _QUESTION_START_RE.match(text):
        return False
    if _SETUP_TASK_WORD_RE.search(text):
        return False
    if _asks_to_find_keys(text):
        return True
    if not (_SETUP_VERB_RE.search(text) and _SETUP_NOUN_RE.search(text)):
        return False
    lower = text.lower()
    explicit_target = bool(
        detect_provider(text)
        or extract_key_from_text(text)
        or "token plan" in lower
        or "provider" in lower
    )
    if not (_SETUP_FIRST_PERSON_RE.search(text) or explicit_target):
        return False
    return bool(
        detect_provider(text) or extract_key_from_text(text) or "token plan" in lower
    )


def key_value(
    key_name: str,
    keychain: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """The value of a named key from the keychain, else the environment."""
    key = _keychain_key(
        key_name, _read_keychain_real(Path(keychain or keychain_path() or ""))
    )
    return key or _env_key(key_name, env)


def mark_status(provider: str, status: str, registry: str | Path | None = None) -> None:
    """Record ok / no_balance / check_failed on a registered provider."""
    canonical = _normalise_provider(provider) or provider
    path = Path(registry or registry_path() or "")
    record = get_provider_record(canonical, path)
    if not record or record.get("status") == status:
        return
    record["status"] = status
    record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    old = _load_registry_file(path)
    providers = [p for p in old.get("providers", []) if p.get("name") != canonical]
    providers.append(record)
    save_registry(
        {"version": 1, "providers": sorted(providers, key=lambda p: p.get("name", ""))},
        path,
    )


# Providers Sensei already answers natively with curated, live-refreshed pickers.
# "find my keys" leaves them alone: a registry record would replace that list.
# Name one explicitly ("configure my openrouter key") to register it anyway.
NATIVE_PROVIDERS = frozenset(
    {"openrouter", "nvidia", "cerebras", "qwen", "poolside", "meta", "opencode-go"}
)


def configure_discovered(
    keychain: str | Path | None = None,
    registry: str | Path | None = None,
    timeout: float = 10.0,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Register every known provider whose key is in the keychain but not yet in the picker."""
    key_path = _read_keychain_real(Path(keychain or keychain_path() or ""))
    registry_file = Path(registry or registry_path() or "")
    done: list[dict[str, Any]] = []
    plan_key = _keychain_key("MIMO_TOKENPLAN_API_KEY", key_path)
    paygo_key = _keychain_key("MIMO_API_KEY", key_path)
    for name, entry in PROVIDER_TABLE.items():
        if name in NATIVE_PROVIDERS:
            continue
        if name == "mimo-paygo":
            # Register the pay-as-you-go lane as its own provider when both
            # MiMo keys are present. With only the pay-as-you-go key, the
            # "mimo" record below uses that key and covers the single lane.
            if not (paygo_key and plan_key):
                continue
            names = [entry.get("key_env")]
        else:
            names = [entry.get("key_env")] + (
                ["MIMO_API_KEY"] if name == "mimo" else []
            )
        if not any(n and _keychain_key(n, key_path) for n in names):
            continue
        if get_provider_record(name, registry_file):
            continue
        done.append(
            configure_provider(
                name,
                keychain=key_path,
                registry=registry_file,
                timeout=timeout,
                env=env,
            )
        )
    if not done:
        return {
            "status": "nothing_new",
            "message": "I looked in the keychain and every key I recognise is already set up. "
            "Tell me the provider's name if it is a new one.",
        }
    parts = [
        f"{r.get('provider', '?')}: {r.get('models_count', 0)} models ({r.get('status')})"
        for r in done
    ]
    return {
        "status": "ok"
        if all(r.get("status") in ("ok", "no_balance") for r in done)
        else "partial",
        "configured": [r.get("provider") for r in done],
        "message": "Found and set up: " + "; ".join(parts) + ".",
    }
