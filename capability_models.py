"""Find a model by what it can DO, from the provider's own live list (2026-12-20).

Lijah's rule: no hard-coded model names. A skill or command asks for a
capability ("vision", "image-generation", ...) and this module reads what the
configured provider says it offers right now. Nothing in this file names a model.

    find("vision", "openrouter", free_only=True)  -> ["<id>", ...] best first
    find("vision", "ollama",     base_url=...)    -> ["<id>", ...]
    find("vision", "gemini",     keys=KEYS)       -> ["<id>", ...]

Where each provider says what a model can do:
  openrouter  architecture.input_modalities / output_modalities, pricing, and
              expiration_date, so retired models drop out by themselves
  ollama      /api/show "capabilities" (authoritative)
  gemini      its list has NO modality field. All that can be read is "can
              generateContent" plus a family prefix, so this is the one lane
              that is a heuristic; it ranks last.

Answers are cached for six hours. If the provider cannot be reached the last
real answer is used; with none, the result is empty and the caller says so.
Read-only: it never writes anything but its own cache file.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

TTL_S = 6 * 3600
MAX_OLLAMA_PROBES = 60

# capability -> (which side of a model, the modality that means it can do it)
CAPABILITIES = {
    # ("param", x) = the provider lists x among a model's supported parameters
    "reasoning": ("param", "reasoning"),
    "vision": ("input", "image"),
    "image-generation": ("output", "image"),
    # Providers only say "audio", so speech and music cannot be told apart.
    "audio-generation": ("output", "audio"),
    "audio-input": ("input", "audio"),
    "video-generation": ("output", "video"),
}
_OLLAMA_CAP = {"vision": "vision", "reasoning": "thinking"}
_GEMINI_NOT_CHAT = re.compile(
    r"embed|tts|image|live|aqa|robot|computer|audio|imagen|veo", re.I
)

Fetch = Callable[..., Any]


def default_cache_path() -> Path:
    return Path.home() / ".master_ai_capabilities.json"


def _fetch(
    url: str, headers: dict | None = None, data: bytes | None = None, timeout: int = 20
) -> Any:
    """GET (or POST when data is given) and parse JSON. None on any failure."""
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


def _price(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _openrouter(cap: str, free_only: bool, fetch: Fetch, now: float) -> list | None:
    body = fetch("https://openrouter.ai/api/v1/models")
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return None
    side, modality = CAPABILITIES[cap]
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    keep = []
    for m in rows:
        arch = m.get("architecture") or {}
        have = (
            m.get("supported_parameters")
            if side == "param"
            else arch.get(f"{side}_modalities")
        )
        if modality not in (have or []):
            continue
        if cap == "vision" and "text" not in (arch.get("output_modalities") or []):
            continue
        if m.get("expiration_date") and str(m["expiration_date"]) <= today:
            continue
        price = m.get("pricing") or {}
        if _price(price.get("prompt")) < 0:  # -1 marks a router, not a model
            continue
        if free_only and not (
            str(price.get("prompt")) == "0" and str(price.get("completion")) == "0"
        ):
            continue
        keep.append(m)
    # Nothing in the list says which reasoning model is strongest; a bigger
    # context window is the closest honest signal, then the newest.
    if cap == "reasoning":

        def rank(m: dict) -> tuple:
            return (m.get("context_length") or 0, m.get("created") or 0)

    else:

        def rank(m: dict) -> tuple:
            return (m.get("created") or 0, m.get("context_length") or 0)

    keep.sort(key=rank, reverse=True)
    return [m["id"] for m in keep if m.get("id")]


def _ollama(cap: str, base_url: str, fetch: Fetch) -> list | None:
    want = _OLLAMA_CAP.get(cap)
    if not want:
        return []
    tags = fetch(base_url.rstrip("/") + "/api/tags")
    rows = tags.get("models") if isinstance(tags, dict) else None
    if not isinstance(rows, list):
        return None
    found = []
    for row in rows[:MAX_OLLAMA_PROBES]:
        name = row.get("name") or row.get("model")
        if not name:
            continue
        shown = fetch(
            base_url.rstrip("/") + "/api/show",
            data=json.dumps({"model": name}).encode(),
        )
        if isinstance(shown, dict) and want in (shown.get("capabilities") or []):
            found.append(name)
    return found


def _gemini(cap: str, key: str | None, fetch: Fetch) -> list | None:
    if cap != "vision" or not key:
        return []
    body = fetch(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
        headers={"x-goog-api-key": key},
    )
    rows = body.get("models") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return None
    ids = []
    for m in rows:
        name = str(m.get("name") or "").removeprefix("models/")
        if (
            "generateContent" in (m.get("supportedGenerationMethods") or [])
            and name.startswith("gemini")
            and not _GEMINI_NOT_CHAT.search(name)
        ):
            ids.append(name)
    return sorted(ids, reverse=True)


def _read_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".caps_")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except OSError:
        pass


def find(
    capability: str,
    provider: str,
    *,
    free_only: bool = False,
    base_url: str = "http://127.0.0.1:11434",
    keys: dict | None = None,
    fetch: Fetch | None = None,
    now: float | None = None,
    cache_path: Path | None = None,
) -> list:
    """Model ids that can do `capability` on `provider`, best first; [] if none
    or the provider cannot be reached and nothing was cached."""
    if capability not in CAPABILITIES:
        raise ValueError(
            f"unknown capability {capability!r}; known: {sorted(CAPABILITIES)}"
        )
    if provider == "gemini" and not (keys or {}).get("gemini"):
        return []  # no key is not an answer: never cache it, a key may be added
    fetch = fetch or _fetch
    now = time.time() if now is None else now
    path = cache_path or default_cache_path()
    slot = f"{capability}|{provider}|{'free' if free_only else 'any'}"
    cache = _read_cache(path)
    hit = cache.get(slot) or {}
    if hit.get("models") is not None and now - float(hit.get("at", 0)) < TTL_S:
        return list(hit["models"])
    if provider == "openrouter":
        got = _openrouter(capability, free_only, fetch, now)
    elif provider == "ollama":
        got = _ollama(capability, base_url, fetch)
    elif provider == "gemini":
        got = _gemini(capability, (keys or {}).get("gemini"), fetch)
    else:
        raise ValueError(f"unknown provider {provider!r}")
    if got is None:  # could not reach it: the last real answer beats nothing
        return list(hit.get("models") or [])
    cache[slot] = {"at": now, "models": got}
    _write_cache(path, cache)
    return list(got)
