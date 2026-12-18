"""Hide API keys and passwords before they reach the screen or a saved chat.

This is the Sensei CLI copy of the web app's reference implementation. Keep the
patterns conservative: only well-known key shapes and ``NAME=value`` assignments
are hidden, so ordinary words are never touched.
"""

from __future__ import annotations

import json
import re
from typing import Any

HIDDEN = "[key hidden]"

# Provider-style keys: a known prefix, a dash or underscore, then a long run
# of key characters. ``tp-`` is MiMo Token Plan; ``sk-`` is MiMo pay-as-you-go.
_PREFIXED_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:sk|tp|gsk|xai|hf|ghp|gho|nvapi|pplx|oc|rk|pk)[-_][A-Za-z0-9][A-Za-z0-9._-]{15,}"
)
# Google-style keys.
_GOOGLE_KEY_RE = re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{30,}")
# NAME=value or NAME: value where NAME says it is a secret.
_ASSIGNED_SECRET_RE = re.compile(
    r"(?i)(\b[A-Z0-9_]*(?:API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD)[A-Z0-9_]*\b\s*[=:][\"']?)"
    r"(?!\[key hidden\])([^\s\"']{8,})"
)
# JSON/YAML-ish keys whose name says they are secret. Applied to structured
# state so a key hidden under a different name still cannot leak.
_SECRET_FIELD_RE = re.compile(
    r"(?i)(^|_)(api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|client[_-]?secret)($|_)"
)


def redact_secrets(text: Any) -> Any:
    """Return ``text`` with keys and secret assignments replaced by a notice.

    Never raises; anything that is not a non-empty string passes through
    unchanged. Running it twice gives the same result.
    """
    if not isinstance(text, str) or not text:
        return text
    out = _ASSIGNED_SECRET_RE.sub(lambda m: m.group(1) + HIDDEN, text)
    out = _PREFIXED_KEY_RE.sub(HIDDEN, out)
    return _GOOGLE_KEY_RE.sub(HIDDEN, out)


def redact_mapping(value: Any) -> Any:
    """Recursively redact a dict/list/JSON-compatible value.

    Field names that say secret are hidden even when the value is not a known
    key shape; text values also run through :func:`redact_secrets`.
    """
    if isinstance(value, dict):
        out = {}
        for key, val in value.items():
            if isinstance(val, str) and _SECRET_FIELD_RE.search(str(key)):
                out[key] = HIDDEN
            else:
                out[key] = redact_mapping(val)
        return out
    if isinstance(value, list):
        return [redact_mapping(item) for item in value]
    if isinstance(value, str):
        return redact_secrets(value)
    return value


def redact_json(text: str) -> str:
    """Redact a JSON document, preserving structure and key names."""
    try:
        return json.dumps(redact_mapping(json.loads(text)), ensure_ascii=False)
    except Exception:
        return redact_secrets(text)
