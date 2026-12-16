#!/usr/bin/env python3
"""Sensei self-reflection harness — PROPOSAL-ONLY (2026-12-14).

Looks at its own recent activity and asks its cloud lane to say "here is how
I can improve." Reads real data only:

  * recent session transcripts        ~/.master_ai_chats/*.chat
  * skill run outcomes / failures     ~/.master_ai_skills/<name>/sessions/*
  * the learning-loop's own analysis  learning_loop.analyze_all()

Feeds a compact snapshot to the same free-OpenRouter model walk used by
scripts/upstream_integrator.py, gets back a structured reflection with
ranked proposals, and writes it to memory/self-reflection.md.

HARD CONSTRAINT (mirrors upstream_integrator and the operator's own rule):
this is READ-ONLY. It never edits code, never writes into a skill, never
touches config, never branches or commits. Its only output is a markdown
proposal for a human to review and apply through the normal gate. Surface,
don't act.

LLM pass costs tokens by design — the operator asked for the deeper
"this is how I should improve" reasoning, not a rule-based summary.

Usage:
    python3 /home/elijah/master-ai-cli/self_reflection.py [--transcripts N] [--model-only]
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent
MEM = REPO / "memory"
CHAT_DIR = Path.home() / ".master_ai_chats"
REFLECTION_MD = MEM / "self-reflection.md"
LOG = MEM / "self-reflection-log.jsonl"

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# Free OpenRouter models, best first. Mirrors upstream_integrator.py: every
# entry ends in ":free" (operator rule 2026-08-27 — no silent paid fallback).
FREE_MODELS = [
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "cohere/north-mini-code:free",
    "google/gemma-4-31b-it:free",
]

MAX_TRANSCRIPTS = 5
TRANSCRIPT_CHARS = 2500  # per transcript, head only
MAX_ERRORS = 15


def _log_line(entry: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def _clean_key(val: str) -> str:
    val = (val or "").strip().strip('"').strip("'")
    if val.startswith("export "):
        val = val[len("export ") :].strip()
    if not val or any(ord(c) > 127 for c in val):
        return ""
    if val.startswith(("<", "[", "«", "REDACTED", "redacted")):
        return ""
    return val.split()[0] if val.split() else ""


def _openrouter_key() -> str:
    """OPENROUTER_API_KEY — keychain first, then process env, then ~/.hermes/.env."""
    keychain = Path.home() / ".master_ai_keys"
    if keychain.exists():
        text = keychain.read_text(errors="replace")
        try:
            k = _clean_key(json.loads(text).get("openrouter", ""))
            if k:
                return k
        except Exception:
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("OPENROUTER_API_KEY="):
                    k = _clean_key(s.split("=", 1)[1])
                    if k:
                        return k
    k = _clean_key(os.environ.get("OPENROUTER_API_KEY", ""))
    if k:
        return k
    env = Path.home() / ".hermes" / ".env"
    if env.exists():
        for ln in env.read_text(errors="replace").splitlines():
            s = ln.strip()
            if s.startswith("export "):
                s = s[len("export ") :].strip()
            if s.startswith("OPENROUTER_API_KEY="):
                k = _clean_key(s.split("=", 1)[1])
                if k:
                    return k
    return ""


def _ask_cloud(messages: list, timeout: int = 300):
    """Reflection call on OpenRouter's FREE tier, walking FREE_MODELS."""
    key = _openrouter_key()
    if not key:
        print("  cloud: no OPENROUTER_API_KEY", flush=True)
        return None
    last_err = "unknown"
    for model in FREE_MODELS:
        if not model.endswith(":free"):
            print(f"  cloud: refusing non-free model '{model}'", flush=True)
            continue
        max_tokens = 4096
        for _attempt in (1, 2):
            payload = {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "stream": False,
            }
            req = urllib.request.Request(
                OPENROUTER_URL,
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {key}",
                    "HTTP-Referer": "http://localhost",
                    "X-Title": "master-ai-self-reflection",
                    "User-Agent": "master-ai-self-reflection/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    d = json.loads(r.read())
                msg = (d.get("choices") or [{}])[0].get("message", {})
                content = (msg.get("content") or "").strip()
                if not content:
                    content = (msg.get("reasoning_content") or "").strip()
                if content:
                    print(f"  cloud: answered by {model}", flush=True)
                    return content
                last_err = f"{model}: empty response"
            except urllib.error.HTTPError as e:
                last_err = f"{model}: HTTP {e.code}"
                print(f"  cloud: {last_err}", flush=True)
                if e.code in (404, 429, 402, 403):
                    break
            except Exception as e:
                last_err = f"{model}: {str(e)[:100]}"
                print(f"  cloud error: {last_err}", flush=True)
            time.sleep(4)
    print(f"  cloud: every free model failed ({last_err})", flush=True)
    return None


def _recent_transcripts(limit: int) -> list[dict]:
    """Head of the most recent .chat files (role + text, tool blocks stripped)."""
    try:
        from session_harvester import _read_chat, _strip_tool_blocks
    except Exception as e:
        print(f"  gather: session_harvester unavailable ({e})", flush=True)
        return []
    chats = sorted(
        CHAT_DIR.glob("*.chat"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    out = []
    for path in chats[:limit]:
        try:
            turns = _read_chat(path)
        except Exception:
            continue
        body = []
        for m in turns:
            role = m.get("role")
            text = (
                _strip_tool_blocks(m.get("text", ""))
                if role == "you"
                else m.get("text", "")
            )
            text = (text or "").strip()
            if text:
                body.append(f"[{role}] {text}")
        joined = "\n".join(body)
        out.append({"file": path.name, "body": joined[:TRANSCRIPT_CHARS]})
    return out


def _skill_health() -> str:
    """Reuse the learning loop's read-only failure analysis."""
    try:
        import learning_loop as ll
    except Exception as e:
        return f"(learning loop unavailable: {e})"
    reports = ll.analyze_all()
    if not reports:
        return "(no skill session history yet)"
    lines = []
    for name, rep in reports.items():
        if rep.total_sessions == 0:
            continue
        lines.append(rep.format_text())
    return "\n\n".join(lines) if lines else "(no skill session history yet)"


def _recent_errors() -> str:
    """Pull the most common recent error messages out of skill session files."""
    errors = []
    skills_root = Path.home() / ".master_ai_skills"
    if not skills_root.is_dir():
        return "(no skill data)"
    for d in skills_root.iterdir():
        sess_dir = d / "sessions"
        if not sess_dir.is_dir():
            continue
        for f in sorted(sess_dir.glob("*.json"))[-20:]:
            try:
                rec = json.loads(f.read_text())
            except Exception:
                continue
            for err in rec.get("errors", []):
                msg = str(err.get("error", ""))[:160]
                if msg:
                    errors.append(msg)
    if not errors:
        return "(no recorded errors)"
    # simple top-N by frequency, no Counter dependency surprises
    from collections import Counter

    top = Counter(errors).most_common(MAX_ERRORS)
    return "\n".join(f"  ({n}x) {m}" for m, n in top)


def _gather_snapshot(limit: int) -> str:
    parts = ["# Recent sessions", ""]
    tx = _recent_transcripts(limit)
    if not tx:
        parts.append("(no recent transcripts)")
    for t in tx:
        parts.append(f"## {t['file']}\n{t['body']}")
    parts.append("\n# Skill health (learning loop)\n")
    parts.append(_skill_health())
    parts.append("\n# Recent error patterns\n")
    parts.append(_recent_errors())
    return "\n".join(parts)


REFLECT_PROMPT = """You are Sensei, a local-first terminal AI agent, reflecting on your own recent behavior. Below is a snapshot of what you did recently: session transcripts, skill health, and error patterns.

Reflect honestly and concretely. Identify what you are doing well, what you keep getting wrong, and what you should change about yourself — your skills, your routing choices, your prompts, or your code.

Respond in EXACTLY this structure:

REFLECTION: <2-4 sentences: your overall self-assessment and the single most important thing to change>

PROPOSALS:
1. [skill|behavior|routing|code|prompt] <specific, actionable improvement — name the file/skill/task type if you can>
2. [skill|behavior|routing|code|prompt] <...>
(continue, up to 8 proposals, ranked most-valuable first)

RULES:
- Be specific and grounded in the snapshot, not generic advice.
- Each proposal must be concrete enough that a human could act on it.
- Propose changes to yourself — do not describe what the user should do.
- If the snapshot shows no clear problem, say so rather than inventing one.

Snapshot:
{snapshot}"""


def _reflect(snapshot: str) -> str | None:
    prompt = REFLECT_PROMPT.format(snapshot=snapshot)
    return _ask_cloud(
        [
            {
                "role": "system",
                "content": "You are a self-reflecting agent. Be honest, specific, and format-compliant.",
            },
            {"role": "user", "content": prompt},
        ]
    )


def _write_reflection(text: str) -> None:
    MEM.mkdir(parents=True, exist_ok=True)
    header = (
        f"# Sensei self-reflection — {datetime.now().isoformat(timespec='seconds')}\n\n"
    )
    existing = REFLECTION_MD.read_text() if REFLECTION_MD.exists() else ""
    # newest on top; keep a bounded history (last ~10 reflections)
    blocks = existing.split("\n# Sensei self-reflection")
    if blocks and blocks[0].strip() == "":
        blocks = blocks[1:]
    keep = blocks[:9]
    history = (
        "\n# Sensei self-reflection" + "\n# Sensei self-reflection".join(keep)
        if keep
        else ""
    )
    REFLECTION_MD.write_text(header + text.strip() + "\n\n" + history)


def main() -> None:
    limit = MAX_TRANSCRIPTS
    if "--transcripts" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--transcripts") + 1])
    print("self-reflection: gathering snapshot...", flush=True)
    snapshot = _gather_snapshot(limit)
    print(f"  snapshot {len(snapshot)} chars", flush=True)

    print("self-reflection: asking cloud to reflect...", flush=True)
    text = _reflect(snapshot)
    if not text or len(text.strip()) < 40:
        _log_line(
            {
                "ts": datetime.now().isoformat(),
                "status": "failed",
                "detail": "cloud unavailable or empty response",
            }
        )
        print("self-reflection: FAILED (no model answered)", flush=True)
        sys.exit(1)

    _write_reflection(text)
    _log_line(
        {
            "ts": datetime.now().isoformat(),
            "status": "ok",
            "detail": f"wrote {REFLECTION_MD} ({len(text)} chars)",
        }
    )
    print(f"self-reflection: wrote {REFLECTION_MD}", flush=True)
    print("---\n" + text[:1200] + ("\n..." if len(text) > 1200 else ""))


if __name__ == "__main__":
    main()
