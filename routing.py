"""Model routing seam for Master AI.

Leaf module: no imports from master_ai, orchestration, dispatch, or context.
All routing logic, metrics, and helpers live here. Other modules import from this.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
import urllib.request
from typing import Any

from sensei_tables import (
    _ACKNOWLEDGMENT_RESPONSES,
    _FILE_INTENT_PATTERNS,
    _FILE_LOCAL_CONTEXT_PHRASES,
    _FILEISH_WORD_HINTS,
    _IMAGE_PATH_RE,
    _STRAY_EMOJI_RE,
    _VISION_INTENT_RE,
    _VISION_NEGATION_LOOKBACK,
    _VISION_NEGATION_RE,
    CLOUD_MODEL_NAMES,
    CODE_WORDS,
    COMPLEX_WORDS,
    OLLAMA_URL,
    REASONING_WORDS,
    ROUTER_METRICS_FILE,
    ROUTER_METRICS_MAX_SCAN,
    WEB_WORDS,
)

__all__ = [
    "MODELS",
    "PINNED_MODEL",
    "DEFAULT_LOCAL_MODEL",
    "_router_metric",
    "_router_recent_events",
    "_router_model_stats",
    "_router_perf_bonus",
    "_rank_route_candidates",
    "_choose_route",
    "format_router_stats",
    "_scrappy_model_present",
    "detect_route",
    "_route_from_fast_classifier",
    "_is_key_backed_model",
    "_is_explicit_vision_request",
    "_matches_terms",
    "_acknowledgment_short_circuit",
    "_classify_intent_fast",
    "_fast_classifier_enabled",
    "_json_object_from_text",
    "_CLOUD_CIRCUITS",
    "_CLOUD_CIRCUIT_REASONS",
    "_NETWORK_DOWN_UNTIL",
    "_cloud_allowed",
    "_cloud_trip",
    "_cloud_trip_network",
    "_cloud_reason",
    "_cloud_remaining",
]


def _fmt_ts(seconds: bool = False) -> str:
    """Lightweight timestamp for routing logs."""
    from datetime import datetime

    now = datetime.now()
    if seconds:
        return now.strftime("%H:%M:%S")
    return now.strftime("%H:%M")


def log(msg: Any) -> None:
    """Best-effort routing log write to the main log file."""
    try:
        from sensei_tables import LOG_FILE

        with open(LOG_FILE, "a") as f:
            f.write(f"[{_fmt_ts(seconds=True)}] {msg}\n")
    except Exception:
        pass


_CLOUD_CIRCUITS: dict[str, float] = {}
_CLOUD_CIRCUIT_REASONS: dict[str, str] = {}
_NETWORK_DOWN_UNTIL = [0.0]  # mutable container for cross-module sharing
_SCRAPPY_CACHE = ""
_SCRAPPY_TS = 0.0


# 2026-10-13: the `or None` here existed only to make the `if not` below
# fall through to the hardware probe when the env var was unset or empty. It
# left the inferred type `str | None`, which propagated into master_ai.py's
# MODEL_MENU (whose first entry is DEFAULT_LOCAL_MODEL) and produced three
# downstream union-attr/arg-type errors on a value that can never actually be
# None past this block -- both branches below assign a str. Use "" instead:
# same falsy fallthrough, honest type.
DEFAULT_LOCAL_MODEL = os.environ.get("MASTER_AI_LOCAL_MODEL", "") or ""
if not DEFAULT_LOCAL_MODEL:
    try:
        import hardware_model as _hardware_model_early

        DEFAULT_LOCAL_MODEL = _hardware_model_early.pick_local_model()
    except Exception:
        DEFAULT_LOCAL_MODEL = "qwen2.5vl:3b"

MODELS = {
    "fast": DEFAULT_LOCAL_MODEL,
    "master": DEFAULT_LOCAL_MODEL,
    "vision": DEFAULT_LOCAL_MODEL,
    "coder": DEFAULT_LOCAL_MODEL,
    "general": DEFAULT_LOCAL_MODEL,
    "heavy": DEFAULT_LOCAL_MODEL,
    "qwen3": "qwen3.5:397b",
    "kimi": "kimi-k2.7-code",
}

PINNED_MODEL = None


def _is_key_backed_model(model: Any) -> bool:
    m = (model or "").lower()
    if (
        m.startswith("nvidia::")
        or m.startswith("cerebras::")
        or m.startswith("groq::")
        or m.startswith("qwen::")
    ):
        return True
    if "::" in m:
        return True
    return m in CLOUD_MODEL_NAMES or "/" in m


def _router_metric(kind: Any, **fields) -> None:
    """Append a compact router/feedback event. Best-effort only."""
    try:
        entry = {"ts": int(time.time()), "kind": kind}
        entry.update(fields)
        with ROUTER_METRICS_FILE.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _router_recent_events(limit: Any = ROUTER_METRICS_MAX_SCAN) -> list:
    try:
        if not ROUTER_METRICS_FILE.exists():
            return []
        lines = ROUTER_METRICS_FILE.read_text(errors="replace").splitlines()
    except Exception:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _router_model_stats(model: Any, task_type: Any | None = None) -> dict:
    def scan(match_task: Any) -> tuple:
        calls = failures = 0
        total_latency = 0.0
        for e in _router_recent_events():
            if e.get("kind") != "model_call" or e.get("model") != model:
                continue
            if match_task and e.get("task_type") not in (match_task, "fallback"):
                continue
            calls += 1
            if not e.get("ok"):
                failures += 1
            total_latency += float(e.get("latency_s") or 0.0)
        return calls, failures, total_latency

    calls, failures, total_latency = scan(task_type)
    if task_type and not calls:
        calls, failures, total_latency = scan(None)
    if not calls:
        return {"calls": 0, "success_rate": None, "avg_latency_s": None}
    return {
        "calls": calls,
        "success_rate": (calls - failures) / calls,
        "avg_latency_s": total_latency / calls,
    }


def _router_perf_bonus(model: Any, task_type: Any) -> float:
    """Small score adjustment from observed outcomes."""
    stats = _router_model_stats(model, task_type=task_type)
    if not stats["calls"]:
        return 0.0
    rate = stats["success_rate"]
    latency = stats["avg_latency_s"] or 0.0
    bonus = (rate - 0.80) * 20.0
    if stats["calls"] >= 3 and rate < 0.50:
        bonus -= 12
    if latency > 300:
        bonus -= 20
    elif latency > 180:
        bonus -= 14
    elif latency > 90:
        bonus -= 8
    elif latency and latency < 8:
        bonus += 3
    return max(-45.0, min(15.0, bonus))


def _rank_route_candidates(candidates: Any) -> list:
    ranked = []
    for cand in candidates:
        c = dict(cand)
        c["perf_bonus"] = round(
            _router_perf_bonus(c.get("model", ""), c.get("task_type", "")), 2
        )
        c["score"] = round(float(c.get("base_score", 0)) + c["perf_bonus"], 2)
        ranked.append(c)
    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked


def _choose_route(candidates: Any, reason_prefix: str = "scored") -> dict:
    ranked = _rank_route_candidates(candidates)
    picked = ranked[0]
    decision = {k: picked[k] for k in ("route", "model") if k in picked}
    decision["reason"] = (
        f"{reason_prefix} → {picked.get('reason', picked.get('model'))} score={picked['score']:.1f}"
    )
    decision["score"] = picked["score"]
    decision["candidates"] = [
        {
            "route": c.get("route"),
            "model": c.get("model"),
            "score": c.get("score"),
            "reason": c.get("reason"),
        }
        for c in ranked
    ]
    return decision


def format_router_stats() -> str:
    events = _router_recent_events(limit=ROUTER_METRICS_MAX_SCAN)
    # model -> accumulated call/ok counters and total latency.
    model_rows: dict[str, dict[str, float]] = {}
    exec_ok = exec_total = 0
    decisions = 0
    for e in events:
        if e.get("kind") == "route_decision":
            decisions += 1
        elif e.get("kind") == "execution":
            exec_total += 1
            exec_ok += 1 if e.get("ok") else 0
        elif e.get("kind") == "model_call":
            key = e.get("model") or "?"
            row = model_rows.setdefault(key, {"calls": 0, "ok": 0, "lat": 0.0})
            row["calls"] += 1
            row["ok"] += 1 if e.get("ok") else 0
            row["lat"] += float(e.get("latency_s") or 0.0)
    lines = ["Router feedback"]
    lines.append(f"   file      : {ROUTER_METRICS_FILE}")
    lines.append(f"   decisions : {decisions}")
    if model_rows:
        parts = []
        for model, row in sorted(model_rows.items(), key=lambda x: -x[1]["calls"])[:8]:
            rate = (row["ok"] / row["calls"]) * 100 if row["calls"] else 0
            avg = row["lat"] / row["calls"] if row["calls"] else 0
            parts.append(f"{model}={row['ok']}/{row['calls']} ok, {avg:.1f}s avg")
        lines.append("   models    : " + " | ".join(parts))
    if exec_total:
        lines.append(f"   execution : {exec_ok}/{exec_total} ok")
    return "\n".join(lines)


def _scrappy_model_present() -> str:
    """Return Ollama tag of the first 'scrappy' model pulled, else ''.
    Cached for 60s so orchestrator calls don't thrash."""
    global _SCRAPPY_CACHE, _SCRAPPY_TS
    now = time.time()
    try:
        if (now - _SCRAPPY_TS) < 60:
            return _SCRAPPY_CACHE
    except Exception:
        pass
    tag = ""
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2) as r:
            body = r.read().decode()
        m = re.search(
            r'"(name|model)"\s*:\s*"([^"]*scrappy[^"]*)"', body, re.IGNORECASE
        )
        if m:
            tag = m.group(2)
    except Exception:
        pass
    _SCRAPPY_CACHE = tag
    _SCRAPPY_TS = now
    return tag


def _matches_terms(text: Any, words: Any, terms: Any) -> bool:
    """True when a term set contains either exact words or phrases."""
    if not terms:
        return False
    single = {t for t in terms if " " not in t}
    phrase = [t for t in terms if " " in t]
    return bool(words & single) or any(p in text for p in phrase)


def _is_explicit_vision_request(text: str) -> bool:
    """Vision routes need an image-extension path or a verb+vision-noun phrase."""
    if _IMAGE_PATH_RE.search(text):
        return True
    m = _VISION_INTENT_RE.search(text)
    if m:
        start = m.start()
        window = text[max(0, start - _VISION_NEGATION_LOOKBACK) : start]
        if _VISION_NEGATION_RE.search(window):
            return False
        return True
    return False


def detect_route(text: str, has_image: bool = False) -> tuple:
    global PINNED_MODEL
    t = text.lower()
    words = set(
        re.sub(r"[^\w\s]", "", t).split()
    )  # strip punctuation so "weather?" matches WEB_WORDS

    if PINNED_MODEL:
        if _is_key_backed_model(PINNED_MODEL):
            return "cloud", PINNED_MODEL, f"selected → {PINNED_MODEL}"
        return "local", PINNED_MODEL, f"selected → {PINNED_MODEL}"

    if has_image or _is_explicit_vision_request(text):
        return (
            "vision",
            MODELS["kimi"],
            "vision → free cloud vision, then Ollama cloud vision, then Gemini",
        )
    if words & CODE_WORDS:
        return "local", MODELS["coder"], f"code → {MODELS['coder']}"
    if _matches_terms(t, words, WEB_WORDS):
        return "web", None, "web → Gemini + search"
    if _matches_terms(t, words, REASONING_WORDS):
        return "cloud", "reasoning", "reasoning lane"
    if _matches_terms(t, words, COMPLEX_WORDS):
        return "local", MODELS["qwen3"], "complex → qwen3.5:cloud (397B)"
    return "local", MODELS["master"], f"general → {MODELS['master']}"


def _acknowledgment_short_circuit(text: Any) -> str:
    low = (text or "").strip().lower()
    if not low or "\n" in low or ":" in low or "/" in low:
        return ""
    normalized = " ".join(re.findall(r"[a-z0-9']+", low))
    if not normalized or len(normalized.split()) > 2:
        return ""
    return _ACKNOWLEDGMENT_RESPONSES.get(normalized, "")


def _fast_classifier_enabled() -> bool:
    flag = os.environ.get("SENSEI_FAST_CLASSIFIER", "0").strip().lower()
    return flag not in {"0", "false", "off", "no"}


def _json_object_from_text(text: Any) -> dict | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _classify_intent_fast(
    user_text: Any, *, model: Any | None = None, timeout_s: Any | None = None
) -> dict | None:
    """Use the installed 3B model as a cheap first-pass intent classifier."""
    text = str(user_text or "").strip()
    if not text or len(text) > 800 or not _fast_classifier_enabled():
        return None
    model = model or MODELS["fast"]
    # 2026-10-13: the env fallback can be any str, and timeout_s may arrive as
    # str | None. Coerce to float first, then let float() parse either shape,
    # so a non-numeric env value raises here rather than deep inside the call.
    timeout_s = float(
        timeout_s
        if timeout_s is not None
        else (os.environ.get("SENSEI_FAST_CLASSIFIER_TIMEOUT") or "4")
    )
    system = (
        "Classify one user message for a local computer-control agent. "
        "Return ONLY compact JSON with keys: intent, confidence, normalized_prompt, reply. "
        "intent is one of: ack, directive, conversation. "
        "Use ack only for short acknowledgments like ok/thanks/roger/got it. "
        "Use directive only for requests about the local machine, files, ports, processes, "
        "or installed software. If directive, normalized_prompt MUST be one of these shapes: "
        '"what\'s on port N", "where is NAME", "find NAME", "list files in PATH", '
        '"open file PATH", "is NAME running", "is NAME installed". '
        "Never output shell commands."
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
        "stream": False,
        "keep_alive": "5m",
        "options": {"temperature": 0, "num_ctx": 512},
    }
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            result = json.loads(resp.read())
    except Exception as e:
        log(f"FAST_CLASSIFIER_ERROR: {e}")
        _router_metric("fast_classifier", model=model, ok=False, error=str(e)[:160])
        return None
    content = (((result or {}).get("message") or {}).get("content") or "").strip()
    obj = _json_object_from_text(content)
    if not obj:
        _router_metric(
            "fast_classifier",
            model=model,
            ok=False,
            error="bad_json",
            latency_s=round(time.time() - t0, 3),
        )
        return None
    intent = str(obj.get("intent") or "").strip().lower()
    try:
        confidence = float(obj.get("confidence") or 0.0)
    except Exception:
        confidence = 0.0
    out = {
        "intent": intent,
        "confidence": max(0.0, min(confidence, 1.0)),
        "normalized_prompt": str(obj.get("normalized_prompt") or "").strip(),
        "reply": str(obj.get("reply") or "").strip(),
        "model": model,
    }
    _router_metric(
        "fast_classifier",
        model=model,
        ok=True,
        intent=out["intent"],
        confidence=out["confidence"],
        latency_s=round(time.time() - t0, 3),
    )
    return out


def _route_from_fast_classifier(user_text: Any) -> dict | None:
    cls = _classify_intent_fast(user_text)
    if not isinstance(cls, dict):
        return None
    intent = str(cls.get("intent") or "").lower()
    try:
        confidence = float(cls.get("confidence") or 0.0)
    except Exception:
        return None
    if confidence < 0.78:
        return None
    if intent == "ack":
        reply = cls.get("reply") or _acknowledgment_short_circuit(user_text) or "Okay."
        return {
            "route": "acknowledgment",
            "response": reply,
            "model": cls.get("model") or MODELS["fast"],
            "reason": f"tier-one classifier ack confidence={confidence:.2f}",
        }
    if intent == "directive":
        normalized = cls.get("normalized_prompt") or user_text
        directive = _deterministic_intent_to_directive(
            normalized
        ) or _deterministic_intent_to_directive(user_text)
        if directive:
            return {
                "route": "deterministic_intent",
                "synth_reply": directive,
                "model": cls.get("model") or MODELS["fast"],
                "reason": f"tier-one classifier directive confidence={confidence:.2f}",
            }
    return None


def strip_emoji_for_intent(text: Any) -> str:
    """Remove emoji so they never change what Sensei thinks was asked.

    Lijah dictates by voice and adds emoji as tone (🤔 ✅ 🧰). They stay in
    the chat as written, but every routing/intent decision reads this
    cleaned copy. Returns the original text when it is nothing but emoji
    (a lone 👍 still means something)."""
    raw = str(text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", _STRAY_EMOJI_RE.sub("", raw)).strip()
    return cleaned or raw.strip()


# One plain token a shell can't misread: letters, digits, _ . - + ~ /
_SAFE_TOKEN_RE = re.compile(r"^[a-z0-9_.+~/-]{1,80}$")
_GENERIC_TARGET_WORDS = {"file", "files", "folder", "folders", "directory", "dir"}


def _file_lookup_glob(low: str) -> str | None:
    """Turn a real file question into a find glob, or None for anything else.

    A real lookup names a file or folder ("where is notes.md", "find the
    libreoffice templates folder on disk"). A question ABOUT something
    ("where is my thinking layer located? is it a script?") is not a file
    name and must reach a model, not become `find / -name '*whole
    sentence*'` (seen live 2026-12-20)."""
    text = low.strip().rstrip("?.!")
    if "?" in text or "," in text or ";" in text:
        return None  # more than one question / a clause list: conversation
    target = None
    for pat in _FILE_INTENT_PATTERNS:
        m = pat.match(text)
        if m:
            target = m.group(1)
            break
    if not target:
        return None
    local_ctx = any(p in text for p in _FILE_LOCAL_CONTEXT_PHRASES)
    for p in _FILE_LOCAL_CONTEXT_PHRASES:
        target = target.replace(p, " ")
    target = re.sub(r"\s+(?:located|saved|stored|kept)$", "", target.strip())
    words = [w for w in target.split() if w not in {"the", "my", "a", "an"}]
    if not words or len(words) > 4:
        return None
    if not all(_SAFE_TOKEN_RE.match(w) for w in words):
        return None
    fileish = len(words) == 1 and (
        "." in words[0] or "_" in words[0] or "/" in words[0] or "*" in words[0]
    )
    if not (local_ctx or fileish or set(words) & _FILEISH_WORD_HINTS):
        return None
    core = [w for w in words if w not in _GENERIC_TARGET_WORDS] or words
    return "*" + "*".join(core) + "*"


def _deterministic_intent_to_directive(normalized: str) -> str | None:
    """Map plain local-machine questions to a directive, no model call.

    Returns None for anything that is not clearly one of these shapes;
    the caller then sends the message to a model. Only checked plain
    tokens ever reach a shell command, always quoted."""
    low = strip_emoji_for_intent(normalized).lower().strip()
    if low.startswith("what") and "port" in low:
        m = re.search(r"port\s+(\d{1,5})\b", low)
        if m:
            return f"RUNTERM: lsof -i :{m.group(1)}"
    if re.match(r"^(?:where|find|locate)\b", low):
        glob = _file_lookup_glob(low)
        if glob:
            return f"RUNTERM: find / -iname {shlex.quote(glob)} 2>/dev/null | head -20"
        return None
    m = re.match(r"^(?:list files in|ls)\s+(\S+)$", low)
    if m and _SAFE_TOKEN_RE.match(m.group(1)):
        return f"RUNTERM: ls -la {shlex.quote(m.group(1))}"
    if low in {"ls", "list files"}:
        return "RUNTERM: ls -la ."
    m = re.match(r"^open file\s+(\S+)$", low)
    if m and _SAFE_TOKEN_RE.match(m.group(1)):
        return f"READ: {m.group(1)}"
    m = re.match(
        r"^is\s+([a-z0-9_.+-]{1,40})\s+(running|installed)$", low.rstrip("?.! ")
    )
    if m:
        q = shlex.quote(m.group(1))
        return f"RUNTERM: which {q} || dpkg -l | grep {q} || rpm -q {q}"
    return None


def _cloud_allowed(provider: Any) -> bool:
    now = time.time()
    if now < _NETWORK_DOWN_UNTIL[0]:
        log(f"CLOUD_SKIP [{provider}]: network circuit open")
        return False
    until = _CLOUD_CIRCUITS.get(provider, 0)
    if until and now < until:
        log(f"CLOUD_SKIP [{provider}]: provider circuit open")
        return False
    return True


def _cloud_trip(provider: Any, reason: Any, seconds: int = 30) -> None:
    _CLOUD_CIRCUITS[provider] = time.time() + seconds
    _CLOUD_CIRCUIT_REASONS[provider] = str(reason)
    log(f"CLOUD_CIRCUIT [{provider}]: {reason} for {seconds}s")


def _cloud_trip_network(reason: Any, seconds: int = 60) -> None:
    """Trip the global network circuit for genuine connectivity failures.

    Plain timeouts are treated as provider-local and do NOT trip the shared circuit.
    """
    if "timed out" in str(reason).lower():
        log(
            f"CLOUD_NETWORK_SKIP: timeout treated as provider-local, not tripping the shared circuit ({reason})"
        )
        return
    _NETWORK_DOWN_UNTIL[0] = time.time() + seconds
    log(f"CLOUD_NETWORK_DOWN: {reason} for {seconds}s")


def _cloud_reason(provider: Any) -> str | None:
    """Return the human-readable reason a provider's circuit is open, or None
    if the circuit is not currently tripped."""
    until = _CLOUD_CIRCUITS.get(provider, 0)
    if not until or time.time() >= until:
        return None
    return _CLOUD_CIRCUIT_REASONS.get(provider)


def _cloud_remaining(provider: Any) -> int:
    """Seconds remaining on a provider's circuit breaker, or 0 if open."""
    until = _CLOUD_CIRCUITS.get(provider, 0)
    return max(0, round(until - time.time())) if until else 0
