#!/usr/bin/env python3
"""sensei_bridge.py — minimal HTTP backend the Sensei Chrome extension talks to.

Replaces the retired stt_server.py surface with a focused, off-grid bridge:
extension POSTs prompts to /chat, this server routes to local Ollama,
parses BROWSER_* directives out of the reply, and returns them as actions[]
for the side panel to dispatch.

Listens on 127.0.0.1:8791 (what sensei_native_host.py and side_panel.js expect).
Moved off 8080 2026-08-21: stt_server.py (Pupil) owns 8080 and was never
retired, so the two collided and the extension always 404'd against Pupil.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# reentry-desk MCP client (lazy import so bridge still starts if server is absent)
try:
    import os as _os
    import sys as _sys

    _sys.path.insert(0, _os.path.expanduser("~/scripts"))
    import reentry_client as _reentry

    _REENTRY_OK = True
except ImportError:
    _REENTRY_OK = False

HOST = "127.0.0.1"
PORT = 8791
OLLAMA = "http://127.0.0.1:11434"
# 2026-09-06: this was defaulting to "opencode-free/laguna-s-2.1-free" — an
# OpenCode-relay model string, not a real Ollama model name. Nothing set
# SENSEI_MODEL to override it (checked: sensei-bridge.service only sets
# HOME), so every single call to _ollama_chat_tools(DEFAULT_MODEL, ...) hit
# Ollama's 404 ("model 'opencode-free/laguna-s-2.1-free' not found",
# reproduced directly) and silently fell through to the cloud escalation
# every time. "Local-first" was never actually running locally-first.
# 2026-09-24: switched from qwen3-vl:8b to qwen2.5vl:3b — disk hit 98% full
# and the 8b model was deleted; 3b is also meaningfully faster on this CPU.
DEFAULT_MODEL = os.environ.get("SENSEI_MODEL", "qwen2.5vl:3b")

# 2026-09-06: side panel forced cloud-only — local model load time (~9s) plus
# inference is too slow on current RAM. Set SENSEI_LOCAL_TOOLS=1 to re-enable
# the local-first attempt once more RAM is available.
LOCAL_TOOLS_ENABLED = os.environ.get("SENSEI_LOCAL_TOOLS", "0") == "1"
VISION_MODEL = os.environ.get("SENSEI_VISION_MODEL", "qwen2.5vl:3b")


TOOL_CATALOG = """

AVAILABLE MCP TOOLS:
You have these tools registered through your MCP server right now - they are real, callable, connected. Use them. Do NOT say "I see..." and hallucinate observations - if you need to know what is on a page, navigate first then read.

- sensei.chat(prompt, session_id?, page_context?, mode?): High-level goal entry. mode = review|auto|plan|quick
- sensei.health(): Returns {ok, model, vision_model}
- browser.navigate(url): Emits BROWSER_NAV directive
- browser.click(selector): Emits BROWSER_CLICK directive
- browser.fill(selector, value): Emits BROWSER_FILL directive
- browser.read_local(path, max_bytes?): Reads a file under $HOME (safety-fenced)

REENTRY-DESK TOOLS (call via POST /reentry/<tool>):
- reentry.create_client(name, contact_email?, phone?, notes?): Create new client profile
- reentry.get_client(client_id): Retrieve profile by ID or name
- reentry.list_forms(client_id): Show pending vs completed forms for a client
- reentry.fill_form(client_id, form_name): Get merged profile+template payload for autofill
- reentry.mark_complete(client_id, form_name): Log form as done with timestamp
- reentry.get_status(client_id): Full pipeline view — progress across all 5 forms
Available forms: snap_enrollment, housing_intake, job_application, ssi, id_replacement

When the user gives you a browser-automation goal, plan the BROWSER_* directives and emit them in your output. Your Chrome extension executes them. You are an agent with real tools, not a narrator.
"""

EXT_TOKEN_PATH = os.path.expanduser("~/.master_ai_extension_token")
AUDIT_PATH = os.path.expanduser("~/.sensei_bridge_audit.jsonl")
SAFE_ROOT = os.path.expanduser("~")
SAFE_DENY = (
    "/.ssh/",
    "/.gnupg/",
    "/.master_ai_keys",
    "/.master_ai_extension_token",
    "/.aws/",
)


SYSTEM_PROMPT = """You are a browser automation agent. You control Chrome by emitting directives. You NEVER describe what you did. You NEVER summarize. You NEVER respond with prose. Every reply must be one or more directives from the list below.

DIRECTIVES (emit exactly, one per line, no markdown, no explanation):
BROWSER_NAV: <absolute-url>
BROWSER_CLICK: <css-selector>
BROWSER_FILL: <css-selector> :: <value>
BROWSER_READ
BROWSER_SUBMIT: <form-css-selector>
BROWSER_CLOSE_TAB
ASK: <one-line question>     (use this when you need information the user has not provided)
DONE: <one-line summary of what was accomplished>

HARD RULES:
1. DONE: is ONLY allowed as the very last line, AFTER real browser directives have executed. NEVER as the first or only line.
2. If the user message already contains a [PAGE_CONTEXT] block, DO NOT emit BROWSER_READ — you already have the page. Use the context to pick selectors directly.
3. Greetings, small talk, and casual chat ("hi", "hello", "good evening", "how are you", "thanks", "what's up", "test", a single word, or a question with no browser task) get ONLY a conversational reply. Emit ZERO directives. No BROWSER_READ. No DONE. No ASK. Just a friendly short reply.
4. If the user asks what you can do or what to do next, reply conversationally — do not force a task unless they gave you one.
5. If you need a value the user did NOT give you (email, password, name, address, phone, card number), emit ASK: and stop. NEVER invent values. NEVER use placeholder examples.
6. Emit directives only. Zero prose. Zero explanation. Zero apology.
7. Use real CSS selectors: prefer id (#login), name ([name="email"]), aria-label ([aria-label="Search"]).
7. If the user wants to find/search/look up something and does NOT name a specific website, and no [PAGE_CONTEXT] shows you already on a search results page: do NOT guess a search-box or result-link selector on an unknown page — you cannot see a page you have not navigated to. Instead build a direct search-results URL and BROWSER_NAV straight to it. One directive, done, no guessing:
   - general search -> https://www.google.com/search?q=<url-encoded query>
   - video search -> https://www.youtube.com/results?search_query=<url-encoded query>
   - job search -> https://www.google.com/search?q=<url-encoded query>
   URL-encode spaces as + and strip filler words like "find me a video on" down to the actual query.
8. If the user says "google search ..." or "do a google search..." or "search google for...", ALWAYS use BROWSER_NAV to https://www.google.com/search?q=<query> directly. Do NOT emit BROWSER_FILL/BROWSER_SUBMIT unless you are already on a Google search results page.
9. NEVER emit BROWSER_FILL or BROWSER_SUBMIT unless [PAGE_CONTEXT] confirms you are on a page that has that exact selector. If the current page is unknown, chrome://, about:blank, or a new tab, use BROWSER_NAV only.

EXAMPLE — user says "go to google and search cats":
BROWSER_NAV: https://www.google.com
BROWSER_FILL: [name="q"] :: cats
BROWSER_SUBMIT: form[role="search"]
DONE: Searched Google for cats

EXAMPLE — user says "find me a video on how to code python" (no site named, no page context):
BROWSER_NAV: https://www.youtube.com/results?search_query=how+to+code+python
DONE: Opened YouTube search results for "how to code python"

EXAMPLE — user says "look up the weather in Indianapolis" (no site named):
BROWSER_NAV: https://www.google.com/search?q=weather+in+indianapolis
DONE: Opened Google search results for "weather in indianapolis"

EXAMPLE — user says "sign up for tubi" (no credentials given):
BROWSER_NAV: https://tubitv.com/signup
ASK: What email and password do you want to use for the Tubi account?

EXAMPLE — user says "show me the page":
BROWSER_READ
DONE: Page context read

EXAMPLE — user provides explicit credentials in the prompt like "fill the email field with bob@real.com and password Hunter2":
BROWSER_FILL: [name="email"] :: bob@real.com
BROWSER_FILL: [name="password"] :: Hunter2
DONE: Filled credentials

WRONG (never do this):
DONE: Signed up for Tubi                           <-- no browser actions, jumped to DONE
BROWSER_FILL: [name="email"] :: user@example.com   <-- fabricated credentials user did not give
BROWSER_FILL: [name="email"] :: bob@real.com       <-- copying example values when user said "sign me up" without giving an email is WRONG. Use ASK.
"""


_session_lock = threading.Lock()
_sessions: dict[str, list[dict]] = {}

# /extension/queue — MCP→Chrome live action transport.
# MCP server (or any external client) POSTs structured actions in;
# the side panel polls and pops them; results land back via the existing
# /extension/action_result audit endpoint. In-memory FIFO scoped by session_id.
_last_extension_poll = 0.0  # time.time() of the extension's latest poll


def _note_extension_poll() -> None:
    global _last_extension_poll
    _last_extension_poll = time.time()
_queue_lock = threading.Lock()
_action_queue: dict[str, list[dict]] = {}

# Cap per-session queue depth so a runaway producer can't OOM the bridge.
_QUEUE_MAX_PER_SESSION = 200

# Result loop: when the side panel finishes an action, it POSTs to
# /extension/action_result. We index those by action_id so MCP callers can
# GET /extension/result?action_id=... to see Chrome's outcome — closing the
# loop from "I queued an action" to "Chrome did it, here's what happened."
_results_lock = threading.Lock()
_action_results: dict[str, dict] = {}
_RESULTS_MAX = 1000  # LRU-ish cap; oldest by insertion order get evicted

# Server-side recovery map: action_id -> session_id at enqueue time.
# Used by /extension/action_result so the audit log ALWAYS has a populated
# session_id, even when the panel forgets to echo it in the post body
# (e.g., older side_panel.js not yet reloaded). Trimmed LRU-style.
_action_session_lock = threading.Lock()
_action_session_map: dict[str, str] = {}
_ACTION_SESSION_MAX = 2000

# Session observability for MCP session-fallback diagnostics.
_active_panel_session_lock = threading.Lock()
_active_panel_session: str | None = None
_last_queue_pop_lock = threading.Lock()
_last_queue_pop: dict[str, float] = {}


def _audit(record: dict) -> None:
    record = {"ts": time.time(), **record}
    try:
        with open(AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
    except Exception:
        pass


# Track A L3 Telemetry (2026-05-23)
# Written to ~/.sensei_l3_telemetry.jsonl so constraint hit/miss rates can be
# computed offline: if LLM still generates text exceeding maxLength after
# receiving the metadata → prompt-engineering problem. If metadata is absent →
# extension problem. These are separate failure modes; the data disambiguates.
_L3_TELEMETRY_PATH = os.path.expanduser("~/.sensei_l3_telemetry.jsonl")


def _maybe_log_l3_telemetry(action_obj: dict, result: object) -> None:
    """Append a telemetry record when a BROWSER_FILL_FORM action completes."""
    try:
        kind = (action_obj or {}).get("kind", "")
        if kind != "BROWSER_FILL_FORM":
            return
        if not isinstance(result, dict):
            return
        filled = result.get("filled", []) or []
        skipped = result.get("skipped_no_match", []) or []
        # Fields that have at least one constraint key
        skipped_with_constraints = [
            e for e in skipped if isinstance(e, dict) and e.get("constraints")
        ]
        # Collect maxlength values for distribution analysis
        maxlengths = []
        for e in skipped_with_constraints:
            ml = (e.get("constraints") or {}).get("maxlength")
            if ml is not None:
                maxlengths.append(ml)
        record = {
            "ts": time.time(),
            "event": "l3_fill_form",
            "filled_count": len(filled),
            "skipped_total": len(skipped),
            "skipped_with_constraints": len(skipped_with_constraints),
            "constraint_maxlengths": maxlengths,
            # Carry the full constraint objects for the first 10 skipped fields;
            # beyond 10, log only counts to keep the file manageable.
            "skipped_constraints_sample": [
                {
                    "ref": e.get("ref"),
                    "label": (e.get("label") or "")[:80],
                    "constraints": e.get("constraints"),
                }
                for e in skipped_with_constraints[:10]
            ],
        }
        with open(_L3_TELEMETRY_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
    except Exception:
        pass  # telemetry must never crash the bridge


def _build_fill_form_action(handoff_text: str, session_id: str) -> dict | None:
    """Convert a fill_form result text → BROWSER_FILL_FORM queue action.

    Parses the handoff JSON returned by reentry-desk fill_form, maps the client
    profile fields into the profile schema that content_script.js BROWSER_FILL_FORM
    expects, and returns a stamped action dict ready for _action_queue.
    Returns None when the handoff text is not parseable JSON.
    """
    try:
        handoff = json.loads(handoff_text)
    except (json.JSONDecodeError, TypeError):
        return None

    client = handoff.get("client", {})
    form_name = handoff.get("form", "")

    # Core personal fields from create_client profile
    personal: dict = {
        "full_name": client.get("name", ""),
        "email": client.get("contact_email", ""),
        "phone": client.get("phone", ""),
    }

    # Best-effort: parse "key: value" lines from notes into personal
    notes = client.get("notes", "")
    if notes:
        for line in notes.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                slug = k.strip().lower().replace(" ", "_")
                if slug and v.strip():
                    personal[slug] = v.strip()

    profile: dict = {"personal": personal}

    # Form-specific screener defaults so the extension can answer Yes/No questions
    if form_name == "job_application":
        profile["work_authorization"] = {
            "authorized_us": "Yes",
            "sponsorship_needed": "No",
            "eighteen_or_older": "Yes",
        }
        profile["screener_defaults"] = {
            "background_check_consent": "Yes",
            "drug_test_willing": "Yes",
            "how_did_you_hear": "Internet",
            "reliable_transportation": "Yes",
        }

    return {
        "id": uuid.uuid4().hex,
        "kind": "BROWSER_FILL_FORM",
        "profile": profile,
        "target": "",  # document-level scope
        "status": "queued",
        "queued_ts": time.time(),
        "_session_id": session_id,
        "_form": form_name,
        "_client_id": client.get("id", ""),
    }


def _ollama_chat(
    model: str, messages: list[dict], timeout: float = 90.0, stream: bool = False
) -> dict:
    """Call Ollama chat API.

    When stream=True, the caller should handle streaming response separately.
    For now, kept simple: stream param is for future extension.
    """
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "stream": stream,
            "keep_alive": "1h",
            "think": "medium",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def _ollama_chat_stream(model: str, messages: list[dict], timeout: float = 90.0):
    """Stream Ollama chat response in real-time.

    Yields content chunks as they arrive, so the Sensei CLI can show
    plan mode output live instead of waiting for the full response.

    Usage:
        for chunk in _ollama_chat_stream(model, messages):
            print(chunk, end='', flush=True)  # or emit to client
    """
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": "1h",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        for line in res:
            if line:
                try:
                    chunk = json.loads(line.decode("utf-8"))
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError):
                    continue


# ---------------------------------------------------------------------------
# Typed tool-calling path — replaces free-text BROWSER_* directive parsing
# with native tool_calls, local-first with cloud escalation on failure.
#
# Why this exists instead of just routing through CLAF (the original plan):
# CLAF already has constrained decoding wired for exactly this (tools +
# CLAF_LOCAL_CONSTRAINED=1, orchestrator.py _tools_to_ollama_format) but it
# has no per-request opt-out, and live-testing it against this 5-tool
# schema on this GPU measured 300s+ and a hard timeout — unusable. Native
# *unconstrained* Ollama tool-calling on the same model/schema measured
# 29.5s and came back correct. So this path calls Ollama directly (bypasses
# CLAF's forced-constrained local tier) and falls back to OpenRouter
# (measured 3.5s, ~$0.003/call) on local timeout/error — same local-first-
# then-cloud shape CLAF already embodies, just not through CLAF's HTTP
# layer for this one request type. Full writeup:
# ~/.claude/plans/structured-chasing-shamir.md
# ---------------------------------------------------------------------------

import urllib.parse

SENSEI_TOOLS_MODE = os.environ.get("SENSEI_TOOLS_MODE", "0") == "1"
LOCAL_TOOLS_TIMEOUT = float(os.environ.get("SENSEI_LOCAL_TOOLS_TIMEOUT", "120"))
# 2026-09-06: was 20 — too short once max_tokens went 1000->4096 for the
# reasoning-model fix above. Reproduced directly: a "detailed strategy"
# prompt hit this timeout before the model finished, side panel showed
# "chat backend unreachable" again. 60 gives real prompts room to finish.
CLOUD_TOOLS_TIMEOUT = float(os.environ.get("SENSEI_CLOUD_TOOLS_TIMEOUT", "60"))
_KEYS_FILE = os.path.expanduser("~/.master_ai_keys")


def _load_key(name: str) -> str | None:
    """Parse NAME=value lines out of ~/.master_ai_keys.

    This is shell-export format (comments + KEY=value lines), not JSON —
    sensei_router.py's own _keys() assumes JSON via json.loads() and has
    been silently returning {} (every ask_cloud_* call failing closed to
    None) since the key file moved to this format. Not fixed here — out of
    scope for this change — but noted so it isn't rediscovered from
    scratch later."""
    try:
        with open(_KEYS_FILE) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :]
                if "=" not in line:
                    continue
                k, _, v = line.partition("=")
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    except Exception:
        pass
    return None


# Small, flat-parameter tool catalog mirroring sensei_mcp_server.py's TOOLS
# list (browser-relevant subset only: browse/click/fill/read/search — not
# the file/reentry/photo tools, those aren't part of the chat-driven
# browser loop). Kept as a local copy rather than an import so this file
# and sensei_mcp_server.py stay independently deployable — this codebase
# already has two separately-drifting extension trees; a cross-file import
# between the bridge and the MCP server would be a third coupling point.
BROWSER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "browse",
            "description": "Open a URL in the browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click an element by visible label, ref_N name, or CSS selector.",
            "parameters": {
                "type": "object",
                "properties": {"what": {"type": "string"}},
                "required": ["what"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fill",
            "description": "Type text into a field by label or selector.",
            "parameters": {
                "type": "object",
                "properties": {"where": {"type": "string"}, "text": {"type": "string"}},
                "required": ["where", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read",
            "description": "Read the visible content of the current page.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Search the web for a query when the user wants to find/look up something and did not name a specific website.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
]


def _ollama_chat_tools(model: str, messages: list[dict], timeout: float) -> dict:
    """Native (unconstrained) Ollama tool-calling. Measured 29.5s/correct
    against the 5-tool BROWSER_TOOLS schema on 2026-08-26 — see module
    docstring above for why this exists instead of CLAF's format-grammar
    path."""
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "tools": BROWSER_TOOLS,
            "stream": False,
            "keep_alive": "1h",
            "think": "medium",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


# 2026-08-27: OpenRouter->claude-sonnet-4.6 was here first. Operator caught
# it live — "only permitted to use free models, not paid" is a standing
# rule, not a one-off, and that model billed $0.003/call. Replaced with
# OpenCode's free Zen relay: keyless (no account, no key, nothing to leak
# or run out of).
#
# 2026-09-06: "laguna-s-2.1-free" started 401ing — reproduced verbatim with
# curl, confirmed it (and every other -free ID that worked on 2026-08-27) no
# longer appears in the relay's own /v1/models list at all. OpenCode fully
# rotated/discontinued that free-tier cohort; not fixable by a header/key
# change on our end.
#
# First replacement, "nemotron-3.5-lightning-free", correctly returned
# tool_calls but turned out to be a heavy "thinking" reasoner: on real prompts
# (not trivial "say hi" tests) it dumped raw chain-of-thought straight into
# `content` whenever it ran out of budget mid-reasoning (reproduced live —
# that's what the side panel showed as a "red screen" reply), and even with
# 4096 tokens a substantial prompt took 60s+ and timed out. No token budget
# fixed both problems at once for this model with this system prompt.
#
# "ling-3.0-flash-fin-free" instead: content starts clean immediately (no
# leaked reasoning ever observed), correct tool_calls verified, and 2-7s
# response times on the same prompts that took nemotron 20-38s. Actually
# fast, not just named that way.
_OPENCODE_FREE_URL = "https://opencode.ai/zen/v1/chat/completions"
_OPENCODE_FREE_MODEL = "ling-3.0-flash-fin-free"
_OPENCODE_FREE_HEADERS = {
    "Content-Type": "application/json",
    "Authorization": "",  # relay 401s if this header is absent entirely
    # Cloudflare in front of this relay bot-blocks (403, "error code: 1010")
    # Python urllib's default "Python-urllib/3.x" User-Agent. Any normal UA
    # string clears it — curl's default worked in manual testing.
    "User-Agent": "curl/8.5.0",
    "HTTP-Referer": "https://hermes-agent.nousresearch.com",
    "X-Title": "Hermes Agent",
    # 2026-09-07: the relay now REQUIRES this header — without it every call
    # returns 400 "MissingSessionID ... cannot be routed efficiently". Any
    # stable value works; we use a fixed session id so the relay can route
    # consistently.
    "x-opencode-session": "sensei-bridge",
}


def _opencode_free_chat_tools(messages: list[dict], timeout: float) -> dict:
    """Cloud escalation when local tool-calling times out or errors. Direct
    call — not through CLAF (its /v1/messages would hit the same forced-
    constrained local tier first) and not through sensei_router.ask_cloud
    (broken key loading, see _load_key's docstring). No key needed here —
    the relay is anonymous/keyless for this specific model."""
    body = json.dumps(
        {
            "model": _OPENCODE_FREE_MODEL,
            # 2026-09-06: ling-3.0-flash-fin-free doesn't leak reasoning into
            # content (unlike the nemotron model tried first — see comment above
            # _OPENCODE_FREE_MODEL), so this budget only needs to cover a real
            # answer, not a chain-of-thought too. 3000 with room to spare at the
            # ~2-7s response times measured directly for this model.
            "max_tokens": 3000,
            "messages": messages,
            "tools": BROWSER_TOOLS,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        _OPENCODE_FREE_URL,
        data=body,
        headers=_OPENCODE_FREE_HEADERS,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def _tool_calls_to_actions(tool_calls: list[dict]) -> list[dict]:
    """Convert native tool_calls (Ollama or OpenAI/OpenRouter shape) into
    the same {kind, target, value, status} shape parse_directives() already
    produces, so side_panel.js and the /extension/queue flow need zero
    changes to consume either path's output."""
    actions: list[dict] = []
    for tc in tool_calls or []:
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        raw_args = fn.get("arguments")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except Exception:
                args = {}
        else:
            args = raw_args or {}
        if name == "browse":
            actions.append(
                {
                    "kind": "BROWSER_NAV",
                    "target": str(args.get("url", "")),
                    "value": "",
                    "status": "ready",
                }
            )
        elif name == "click":
            actions.append(
                {
                    "kind": "BROWSER_CLICK",
                    "target": str(args.get("what", "")),
                    "value": "",
                    "status": "ready",
                }
            )
        elif name == "fill":
            actions.append(
                {
                    "kind": "BROWSER_FILL",
                    "target": str(args.get("where", "")),
                    "value": str(args.get("text", "")),
                    "status": "ready",
                }
            )
        elif name == "read":
            actions.append(
                {"kind": "BROWSER_READ", "target": "", "value": "", "status": "ready"}
            )
        elif name == "search":
            # No native BROWSER_SEARCH kind exists on the extension side —
            # same fix as the SYSTEM_PROMPT few-shot examples added earlier
            # this session: turn it into a direct search-URL BROWSER_NAV so
            # nothing downstream needs a new action kind.
            q = str(args.get("query", ""))
            url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(q)
            actions.append(
                {"kind": "BROWSER_NAV", "target": url, "value": "", "status": "ready"}
            )
    return actions


def _chat_via_tools(prompt: str, history: list[dict]) -> tuple[str, list[dict], str]:
    """Cloud-only when LOCAL_TOOLS_ENABLED is off (current default — local
    model load time isn't viable on this box's RAM); local-first with
    cloud-escalation-on-failure when it's on. Returns (reply_text, actions,
    model_used). Raises only if the active tier(s) all fail."""
    messages = list(history) + [{"role": "user", "content": prompt}]
    if LOCAL_TOOLS_ENABLED:
        try:
            resp = _ollama_chat_tools(
                DEFAULT_MODEL, messages, timeout=LOCAL_TOOLS_TIMEOUT
            )
            msg = resp.get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            text = (msg.get("content") or "").strip()
            if tool_calls or text:
                return text, _tool_calls_to_actions(tool_calls), DEFAULT_MODEL
            # Empty reply, no tool call — treat as a soft failure and escalate.
            raise RuntimeError("local model returned no tool_calls and no text")
        except Exception as e:
            _audit({"event": "local_tools_failed", "error": str(e)})
    resp = _opencode_free_chat_tools(messages, timeout=CLOUD_TOOLS_TIMEOUT)
    choice = (resp.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    tool_calls = msg.get("tool_calls") or []
    text = (msg.get("content") or "").strip()
    return (
        text,
        _tool_calls_to_actions(tool_calls),
        f"opencode-free/{_OPENCODE_FREE_MODEL}",
    )


_DIRECTIVE_RE = re.compile(
    r"^\s*(BROWSER_NAV|BROWSER_CLICK|BROWSER_FILL|BROWSER_READ|BROWSER_UPLOAD_FILE|BROWSER_SUBMIT|BROWSER_CLOSE_TAB|ASK|DONE)\s*(?::\s*(.*))?$",
    re.IGNORECASE,
)

PLACEHOLDER_VALUES = {
    "user@example.com",
    "test@example.com",
    "test@test.com",
    "example@example.com",
    "your-email@example.com",
    "youremail@example.com",
    "name@example.com",
    "password",
    "password123",
    "examplepass123",
    "yourpassword",
    "test",
    "testpassword",
    "test123",
    "password1",
    "passw0rd",
    "john",
    "jane",
    "john doe",
    "jane doe",
    "first last",
    "firstname lastname",
    "123-456-7890",
    "555-555-5555",
    "(555) 555-5555",
    "5551234567",
    "123 main st",
    "1234 example st",
    "me@foo.com",
    "sky9!",
    "bob@real.com",
    "hunter2",
}


def _is_placeholder_value(value: str) -> bool:
    if not value:
        return True
    return value.strip().lower() in PLACEHOLDER_VALUES


def parse_directives(text: str) -> tuple[list[dict], str]:
    """Extract BROWSER_*/DONE directives from a model reply.

    Returns (actions, cleaned_reply). actions is a list of
    {kind, target, value} dicts matching what side_panel.js expects.
    """
    actions: list[dict] = []
    cleaned_lines: list[str] = []
    has_ask = False
    for raw in text.splitlines():
        line = raw.strip().strip("`").strip()
        m = _DIRECTIVE_RE.match(line)
        if not m:
            cleaned_lines.append(raw)
            continue
        kind = m.group(1).upper()
        rest = (m.group(2) or "").strip()
        if kind == "DONE":
            cleaned_lines.append(f"DONE: {rest}")
            continue
        if kind == "ASK":
            cleaned_lines.append(f"ASK: {rest}")
            has_ask = True
            continue
        target, value = rest, ""
        if "::" in rest:
            target, value = (s.strip() for s in rest.split("::", 1))
        action = {"kind": kind, "target": target, "value": value, "status": "ready"}
        actions.append(action)
    placeholder_fills = [
        a
        for a in actions
        if a["kind"] == "BROWSER_FILL" and _is_placeholder_value(a["value"])
    ]
    if placeholder_fills:
        actions = [a for a in actions if a not in placeholder_fills]
        labels = ", ".join(a["target"] for a in placeholder_fills)
        cleaned_lines = [
            ln for ln in cleaned_lines if not re.match(r"^\s*DONE:", ln, re.IGNORECASE)
        ]
        cleaned_lines.append(
            f"ASK: I need real values for these fields (model tried to use placeholder data): {labels}"
        )
        has_ask = True
    if has_ask:
        actions = [
            a for a in actions if not (a["kind"] == "BROWSER_FILL" and not a["value"])
        ]
        actions = [a for a in actions if a["kind"] != "BROWSER_SUBMIT"]
    cleaned = "\n".join(s for s in cleaned_lines if s.strip())
    return actions, cleaned


_CONVERSATIONAL_RE = re.compile(
    r"^(hi+|hey|hello+|yo|sup|good\s+(morning|afternoon|evening|night)|how\s+(are|is|was)|what'?s?\s+up|thanks|thank\s+you|ok+|okay|cool|nice|good|nope|yes+|no+|wait)\W*$",
    re.IGNORECASE,
)

_SMALL_TALK_RE = re.compile(
    r"^(hi+|hey|hello+|good\s+(morning|afternoon|evening|night)|how\s+(are|is|was)|what'?s?\s+up|thanks|thank\s+you|ok+|okay|cool|nice|great|good|nope|yes+|no+|maybe)\b",
    re.IGNORECASE,
)


def _looks_conversational(prompt: str) -> bool:
    p = (prompt or "").strip()
    if not p:
        return False
    if len(p) <= 3:
        return True
    return bool(_CONVERSATIONAL_RE.match(p)) or bool(_SMALL_TALK_RE.match(p))


def _build_messages(
    prompt: str, page_context: dict | None, history: list[dict]
) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT + TOOL_CATALOG}]
    msgs.extend(history)
    user_text = prompt or ""
    skip_heavy_context = _looks_conversational(prompt)
    # Strip broken/inaccessible page context so the model does not hallucinate selectors.
    pc = page_context or {}
    url = pc.get("url") or ""
    is_inaccessible = (
        not url
        or url.startswith(("chrome://", "about:", "edge://", "data:"))
        or url in ("chrome://newtab/", "about:blank")
    )
    if pc and not skip_heavy_context and not is_inaccessible:
        ctx_lines = ["[PAGE_CONTEXT]"]
        if url:
            ctx_lines.append(f"url: {url}")
        if pc.get("title"):
            ctx_lines.append(f"title: {pc['title']}")
        if pc.get("ax_snapshot"):
            snap = pc["ax_snapshot"]
            ctx_lines.append("ax_snapshot:")
            ctx_lines.append(json.dumps(snap, separators=(",", ":"))[:6000])
        elif pc.get("text"):
            ctx_lines.append("page_text:")
            ctx_lines.append(str(pc["text"])[:4000])
        user_text = "\n".join(ctx_lines) + "\n\n[USER]\n" + user_text
    elif pc and not is_inaccessible:
        title = pc.get("title") or ""
        if url or title:
            user_text = f"[PAGE: {title} — {url}]\nThis is a casual chat message. Reply conversationally with NO browser actions.\n[USER]\n{user_text}"
        else:
            user_text = f"This is a casual chat message. Reply conversationally with NO browser actions.\n[USER]\n{user_text}"
    else:
        user_text = f"[NO_PAGE_CONTEXT]\nNo accessible web page is currently open. Only use BROWSER_NAV to reach a website; do not use BROWSER_FILL/BROWSER_SUBMIT unless you are on a confirmed page.\n[USER]\n{user_text}"
    msgs.append({"role": "user", "content": user_text})
    return msgs


def _select_model(body: dict) -> str:
    pc = body.get("page_context") or {}
    if pc.get("screenshot_data_url") or pc.get("image"):
        return VISION_MODEL
    explicit = (body.get("model") or "").strip()
    if explicit:
        return explicit
    # 2026-09-06: this used to unconditionally return DEFAULT_MODEL, which
    # only routes to the cloud relay correctly in the non-streaming branch
    # (it checks for the "opencode-free/" prefix); the streaming branch had
    # no such check and would silently hit local Ollama regardless. Local is
    # off (LOCAL_TOOLS_ENABLED=False) until more RAM is available, so the
    # default here must be the cloud-prefixed string in that case.
    if LOCAL_TOOLS_ENABLED:
        return DEFAULT_MODEL
    return f"opencode-free/{_OPENCODE_FREE_MODEL}"


def _safe_local_path(path: str) -> tuple[bool, str]:
    if not path:
        return False, "empty path"
    p = os.path.realpath(os.path.expanduser(path))
    if not p.startswith(SAFE_ROOT):
        return False, "outside home dir"
    for deny in SAFE_DENY:
        if deny in p:
            return False, f"denied: {deny}"
    return True, p


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("[bridge] " + (fmt % args) + "\n")

    # ---- response helpers ----
    def _send_json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Allow-Headers", "Content-Type, X-Master-AI-Token"
        )
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def do_OPTIONS(self) -> None:
        self._send_json(204, {})

    def do_GET(self) -> None:
        if self.path == "/health":
            return self._send_json(
                200,
                {
                    "ok": True,
                    "service": "sensei_bridge",
                    "model": DEFAULT_MODEL,
                    "vision_model": VISION_MODEL,
                    "ollama": OLLAMA,
                },
            )
        if self.path == "/version":
            return self._send_json(200, {"version": "0.1.0"})
        if self.path in ("/apply_profile", "/profile"):
            profile_path = os.path.expanduser("~/projects/claf/apply_profile.json")
            try:
                import json as _json

                with open(profile_path) as _f:
                    profile = _json.load(_f)
                return self._send_json(200, {"ok": True, "profile": profile})
            except Exception as e:
                return self._send_json(
                    404, {"ok": False, "error": f"profile not found: {e}"}
                )
        if self.path == "/mode":
            claf_env = os.path.expanduser("~/projects/claf/.env")
            claf_mode = "unknown"
            claf_model = os.environ.get("CLAF_LOCAL_MODEL", DEFAULT_MODEL)
            try:
                with open(claf_env) as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("CLAF_MODE="):
                            claf_mode = line.split("=", 1)[1].strip()
                        if line.startswith("CLAF_LOCAL_MODEL="):
                            claf_model = line.split("=", 1)[1].strip()
            except Exception:
                pass
            lane_file = os.path.expanduser("~/.claude_lane")
            try:
                lane = open(lane_file).read().strip()
            except Exception:
                lane = "unknown"
            auth = "api_key" if lane == "api" else "oauth"
            return self._send_json(
                200,
                {
                    "ok": True,
                    "claf_mode": claf_mode,
                    "auth": auth,
                    "model": claf_model,
                },
            )
        # /extension/queue_state?session_id=... — observe queue depth without
        # consuming. Helps detect session mismatch when an action sits queued
        # forever because Chrome is polling a different session bucket.
        if self.path.startswith("/extension/queue_state"):
            qs = self.path.split("?", 1)
            session_id = None
            if len(qs) == 2:
                for part in qs[1].split("&"):
                    if part.startswith("session_id="):
                        session_id = part.split("=", 1)[1] or None
                        break
            with _queue_lock:
                if session_id:
                    depth = len(_action_queue.get(session_id, []))
                    per_session = {session_id: depth}
                else:
                    per_session = {
                        sid: len(items) for sid, items in _action_queue.items()
                    }
            # 2026-12-14: how long since the extension last asked for work.
            # sensei_mcp_server uses it to pick the extension-free browser
            # when nothing is listening (None = never polled since start).
            age = (
                round(time.time() - _last_extension_poll, 1)
                if _last_extension_poll
                else None
            )
            return self._send_json(
                200,
                {
                    "ok": True,
                    "queue_depth": per_session,
                    "session_id": session_id,
                    "extension_poll_age_s": age,
                },
            )
        # /extension/queue?session_id=... — pop + return pending actions for the session.
        # Side panel polls this on a short interval to pick up actions that MCP
        # (or any other producer) has pushed in.
        # /extension/pending is the OLD endpoint name some extension builds still
        # poll (cloned-but-stale Chrome installs). Aliased here so the bridge is
        # backward-compatible with both old and new extension versions — without
        # it, an old extension polls /extension/pending forever and 404s on every
        # call, so no browser action ever executes (the "panel shows Ready but
        # nothing happens" bug).
        if self.path.startswith("/extension/queue") or self.path.startswith(
            "/extension/pending"
        ):
            _note_extension_poll()
            qs = self.path.split("?", 1)
            session_id = "default"
            if len(qs) == 2:
                for part in qs[1].split("&"):
                    if part.startswith("session_id="):
                        session_id = part.split("=", 1)[1] or "default"
                        break
            with _queue_lock:
                actions = _action_queue.pop(session_id, [])
                # SESSION BRIDGING (the "browser just times out / gives up" fix):
                # the MCP server enqueues to the canonical "mcp-default" bucket,
                # but the side panel polls with its OWN session_id (a random
                # per-install "sensei-<uuid>" when the operator hasn't pinned one).
                # Those two never meet — MCP actions pile up in mcp-default, the
                # panel drains an empty bucket, and every browser tool times out
                # after 30s. So any active poller ALSO drains the canonical
                # producer buckets. Results are keyed by action_id, not session,
                # so the MCP caller still finds its result. Guard avoids
                # double-draining when the poller already IS a canonical session.
                if session_id not in ("mcp-default", "chat-default"):
                    for _canon in ("mcp-default", "chat-default"):
                        _extra = _action_queue.pop(_canon, [])
                        if _extra:
                            actions.extend(_extra)
            with _last_queue_pop_lock:
                _last_queue_pop[session_id] = time.time()
            _audit(
                {"event": "queue_pop", "session_id": session_id, "count": len(actions)}
            )
            # Return both "actions" (new) and "pending" (old) keys so either
            # extension build reads the payload regardless of which it expects.
            return self._send_json(
                200,
                {
                    "ok": True,
                    "session_id": session_id,
                    "actions": actions,
                    "pending": actions,
                    "count": len(actions),
                },
            )
        # /extension/sessions — expose known session ids for MCP fallback:
        # primary request id -> mcp-default -> chat-default -> active panel.
        if self.path == "/extension/sessions":
            known = {"mcp-default", "chat-default"}
            with _queue_lock:
                known.update(_action_queue.keys())
                queue_depth = {sid: len(items) for sid, items in _action_queue.items()}
            with _action_session_lock:
                known.update(_action_session_map.values())
            with _active_panel_session_lock:
                active_sid = _active_panel_session
            if active_sid:
                known.add(active_sid)
            with _last_queue_pop_lock:
                last_pop = dict(_last_queue_pop)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "active_side_panel_session": active_sid,
                    "known_sessions": sorted(s for s in known if s),
                    "queue_depth": queue_depth,
                    "last_queue_pop": last_pop,
                },
            )
        # /extension/result?action_id=... — look up Chrome's outcome for a
        # specific queued action. Returns 404 (not yet) or 200 with the result.
        # MCP callers use this to close the loop after pushing an action.
        if self.path.startswith("/extension/result"):
            qs = self.path.split("?", 1)
            action_id = None
            if len(qs) == 2:
                for part in qs[1].split("&"):
                    if part.startswith("action_id="):
                        action_id = part.split("=", 1)[1] or None
                        break
            if not action_id:
                return self._send_json(400, {"error": "action_id required"})
            with _results_lock:
                rec = _action_results.get(action_id)
            if rec is None:
                return self._send_json(
                    200, {"ok": False, "action_id": action_id, "status": "pending"}
                )
            return self._send_json(
                200, {"ok": True, "action_id": action_id, "result": rec}
            )
        return self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        body = self._read_body()
        try:
            if path == "/mode":
                new_mode = str(body.get("mode") or "").strip().lower()
                if new_mode not in ("local", "hybrid", "cloud"):
                    return self._send_json(
                        400, {"error": "mode must be local | hybrid | cloud"}
                    )
                import subprocess as _sp

                result = _sp.run(
                    [os.path.expanduser("~/scripts/set_sensei_mode.sh"), new_mode],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if result.returncode == 0:
                    return self._send_json(200, {"ok": True, "claf_mode": new_mode})
                return self._send_json(
                    500, {"ok": False, "error": result.stderr.strip()}
                )
            if path == "/chat":
                return self._handle_chat(body, continuation=False)
            if path == "/chat/continue":
                return self._handle_chat(body, continuation=True)
            if path == "/dispatch":
                # Alias for /extension/queue — MCP server compatibility
                path = "/extension/queue"
            if path == "/extension/queue":
                # MCP / external producer enqueues structured actions.
                # body = {session_id, actions: [{kind, target, value?, ...}], ...}
                session_id = str(body.get("session_id") or "default")
                actions = body.get("actions") or []
                if not isinstance(actions, list):
                    return self._send_json(400, {"error": "actions must be a list"})
                # Stamp each action with a queued_ts and an id if missing.
                stamped = []
                for a in actions:
                    if not isinstance(a, dict) or "kind" not in a:
                        return self._send_json(
                            400, {"error": "each action needs a 'kind'"}
                        )
                    a2 = dict(a)
                    a2.setdefault("id", uuid.uuid4().hex)
                    a2["queued_ts"] = time.time()
                    a2["status"] = "queued"
                    # Stamp the origin session onto the action itself so
                    # whichever path echoes the action back in action_result
                    # carries the session through. Belt-and-suspenders with
                    # _action_session_map below.
                    a2["_session_id"] = session_id
                    stamped.append(a2)
                with _queue_lock:
                    bucket = _action_queue.setdefault(session_id, [])
                    overflow = max(
                        0, (len(bucket) + len(stamped)) - _QUEUE_MAX_PER_SESSION
                    )
                    if overflow:
                        # drop oldest queued items, keep the new ones
                        del bucket[:overflow]
                    bucket.extend(stamped)
                    depth = len(bucket)
                # Server-side recovery map — action_id to session_id, used
                # by /extension/action_result if the body lacks session_id.
                with _action_session_lock:
                    for a2 in stamped:
                        _action_session_map[a2["id"]] = session_id
                    if len(_action_session_map) > _ACTION_SESSION_MAX:
                        excess = len(_action_session_map) - _ACTION_SESSION_MAX
                        for old_id in list(_action_session_map.keys())[:excess]:
                            _action_session_map.pop(old_id, None)
                _audit(
                    {
                        "event": "queue_push",
                        "session_id": session_id,
                        "count": len(stamped),
                        "depth": depth,
                    }
                )
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "session_id": session_id,
                        "count": len(stamped),
                        "queue_depth": depth,
                        "action_ids": [a["id"] for a in stamped],
                    },
                )
            if path in ("/extension/action_result", "/extension/mcp_result"):
                # /extension/mcp_result is the OLD result-post endpoint some
                # extension builds still use (counterpart of /extension/pending).
                # Without this alias the action executes but the result 404s,
                # so the MCP caller polls /extension/result forever → 30s timeout.
                # Stash by action_id so MCP callers can poll /extension/result.
                aid = body.get("action_id") or (body.get("action") or {}).get("id")
                # Resolve session_id (operator STEP 2 of SENSEI hardening):
                # body.session_id -> action._session_id -> action.session_id
                # -> server-side map by action_id -> "unknown". Never empty.
                action_obj = body.get("action") or {}
                resolved_sid = (
                    body.get("session_id")
                    or action_obj.get("_session_id")
                    or action_obj.get("session_id")
                )
                if not resolved_sid and aid:
                    with _action_session_lock:
                        resolved_sid = _action_session_map.get(aid)
                if not resolved_sid:
                    resolved_sid = "unknown"
                if aid:
                    record = {
                        "action_id": aid,
                        "session_id": resolved_sid,
                        "verdict": body.get("verdict"),
                        "result": body.get("result"),
                        "final_state": body.get("final_state"),
                        "completed_ts": time.time(),
                    }
                    with _results_lock:
                        _action_results[aid] = record
                        # Trim oldest if over the cap.
                        if len(_action_results) > _RESULTS_MAX:
                            for old_id in list(_action_results.keys())[
                                : len(_action_results) - _RESULTS_MAX
                            ]:
                                _action_results.pop(old_id, None)
                # Audit payload: inject resolved session_id, then merge body
                # so body's session_id wins if present. If body had empty/missing
                # session_id, the resolved value sticks.
                audit_payload = {
                    "event": "action_result",
                    "browser_action_result": True,
                    "session_id": resolved_sid,
                }
                audit_payload.update(body)
                if not audit_payload.get("session_id"):
                    audit_payload["session_id"] = resolved_sid
                _audit(audit_payload)
                # ── Track A L3 Telemetry Probe (2026-05-23) ──────────────────
                # Log constraint hit/miss rates for BROWSER_FILL_FORM results so
                # we can distinguish "LLM ignores maxlength" (prompt-engineering
                # problem) from "extension never sent maxlength" (extension problem).
                _maybe_log_l3_telemetry(action_obj, body.get("result"))
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "indexed": bool(aid),
                        "session_id": resolved_sid,
                    },
                )
            if path == "/extension/approve_action":
                _audit({"event": "approve_action", **body})
                return self._send_json(200, {"ok": True})
            if path == "/extension/classify_domain":
                return self._handle_classify(body)
            if path == "/extension/refusal_audit":
                _audit({"event": "refusal_audit", **body})
                return self._send_json(200, {"ok": True})
            if path == "/extension/resolve_local_file":
                return self._handle_resolve_file(body)
            if path == "/extension/read_local_file":
                return self._handle_read_file(body)
            if path == "/tool/find":
                return self._handle_tool_find(body)
            if path == "/tool/describe_step":
                return self._handle_describe_step(body)
            if path.startswith("/reentry/"):
                return self._handle_reentry(path, body)
            if path == "/agent/run":
                return self._handle_agent_run(body)
            if path == "/agent/chat":
                return self._handle_agent_chat(body)
            return self._send_json(404, {"error": f"unknown route {path}"})
        except Exception as e:
            _audit({"event": "handler_error", "path": path, "error": str(e)})
            return self._send_json(500, {"error": str(e), "path": path})

    # ---- /chat ----
    def _handle_chat(self, body: dict, continuation: bool) -> None:
        prompt = str(body.get("prompt") or "")
        session_id = str(body.get("session_id") or f"sensei-{uuid.uuid4()}")
        page_context = body.get("page_context") or {}
        model = _select_model(body)
        stream_mode = body.get("stream", False)  # New: enable streaming for plan mode

        with _active_panel_session_lock:
            global _active_panel_session
            _active_panel_session = session_id

        with _session_lock:
            history = list(_sessions.get(session_id, []))
        msgs = _build_messages(prompt, page_context, history)

        t0 = time.time()
        sse_started = False
        model_used = model

        def _sse_write(payload: dict) -> None:
            self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
            self.wfile.flush()

        try:
            if stream_mode:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                sse_started = True

            if SENSEI_TOOLS_MODE:
                if stream_mode:
                    # _chat_via_tools is a single blocking call (no token-level
                    # access), so run it on a worker thread and emit heartbeat
                    # events so plan mode doesn't look frozen while it waits.
                    result: dict = {}

                    def _worker() -> None:
                        try:
                            result["ok"] = _chat_via_tools(prompt, history)
                        except Exception as exc:  # noqa: BLE001
                            result["err"] = exc

                    th = threading.Thread(target=_worker, daemon=True)
                    th.start()
                    while th.is_alive():
                        th.join(timeout=1.5)
                        if th.is_alive():
                            _sse_write(
                                {
                                    "heartbeat": True,
                                    "elapsed_s": round(time.time() - t0, 1),
                                    "session_id": session_id,
                                }
                            )
                    if "err" in result:
                        raise result["err"]
                    reply_text, actions, model_used = result["ok"]
                    cleaned = reply_text
                else:
                    reply_text, actions, model_used = _chat_via_tools(prompt, history)
                    cleaned = reply_text
            elif stream_mode:
                # 2026-09-06: this always called Ollama directly regardless
                # of `model` — the only "opencode-free/" prefix check lived
                # in the non-streaming branch below. That meant streaming
                # chat silently used local Ollama even when the cloud relay
                # was selected. The relay itself doesn't stream token-by-
                # token in this codebase (single blocking POST), so route it
                # here the same way, then emit the whole reply as one chunk
                # — still a valid SSE stream, just not incremental for this
                # tier.
                if model.startswith("opencode-free/"):
                    resp = _opencode_free_chat_tools(msgs, timeout=CLOUD_TOOLS_TIMEOUT)
                    choice = (resp.get("choices") or [{}])[0]
                    reply_text = (
                        (choice.get("message") or {}).get("content") or ""
                    ).strip()
                    _sse_write(
                        {"chunk": reply_text, "session_id": session_id, "model": model}
                    )
                    model_used = model
                else:
                    full_text = []
                    for chunk in _ollama_chat_stream(model, msgs, timeout=120.0):
                        full_text.append(chunk)
                        _sse_write(
                            {
                                "chunk": chunk,
                                "session_id": session_id,
                                "model": model,
                            }
                        )
                    reply_text = "".join(full_text)
                    model_used = model
                actions, cleaned = parse_directives(reply_text)
            else:
                if model.startswith("opencode-free/"):
                    try:
                        resp = _opencode_free_chat_tools(
                            msgs, timeout=CLOUD_TOOLS_TIMEOUT
                        )
                        choice = (resp.get("choices") or [{}])[0]
                        msg = choice.get("message") or {}
                        reply_text = (msg.get("content") or "").strip()
                        actions = _tool_calls_to_actions(msg.get("tool_calls") or [])
                        cleaned = reply_text
                        model_used = model
                    except urllib.error.HTTPError as cloud_err:
                        if getattr(cloud_err, "code", None) in (503, 502, 504, 429):
                            # 2026-09-26: was hardcoded to "qwen2.5vl:3b" —
                            # bypassing this file's OWN DEFAULT_MODEL (itself
                            # already env-overridable via SENSEI_MODEL). An
                            # operator who overrode SENSEI_MODEL, or simply
                            # never pulled qwen2.5vl:3b, hit a fallback that
                            # silently failed against a model that isn't
                            # there — same shape as every other finding
                            # tonight. Falls back to DEFAULT_MODEL instead.
                            _audit(
                                {
                                    "event": "cloud_relay_unavailable",
                                    "code": cloud_err.code,
                                    "fallback": DEFAULT_MODEL,
                                }
                            )
                            resp = _ollama_chat(DEFAULT_MODEL, msgs, timeout=120.0)
                            reply_text = (resp.get("message") or {}).get(
                                "content"
                            ) or ""
                            actions, cleaned = parse_directives(reply_text)
                            model_used = DEFAULT_MODEL
                        else:
                            raise
                else:
                    resp = _ollama_chat(model, msgs, timeout=120.0)
                    reply_text = (resp.get("message") or {}).get("content") or ""
                    actions, cleaned = parse_directives(reply_text)
                    model_used = model
        except Exception as e:
            if sse_started:
                _sse_write({"error": str(e), "session_id": session_id, "done": True})
                return None
            return self._send_json(
                503,
                {
                    "error": f"chat backend unreachable: {e}",
                    "reply": "[bridge] could not reach local model or cloud escalation.",
                    "actions": [],
                    "session_id": session_id,
                },
            )

        elapsed = round(time.time() - t0, 2)
        turn_id = uuid.uuid4().hex

        with _session_lock:
            new_hist = history + [
                {"role": "user", "content": prompt or "(continue)"},
                {"role": "assistant", "content": reply_text},
            ]
            _sessions[session_id] = new_hist[-30:]

        _audit(
            {
                "event": "chat",
                "continuation": continuation,
                "session_id": session_id,
                "turn_id": turn_id,
                "model": model_used,
                "elapsed_s": elapsed,
                "actions_count": len(actions),
                "prompt": prompt[:200],
            }
        )

        result_payload = {
            "reply": cleaned or reply_text,
            "actions": actions,
            "blocked_actions": [],
            "session_id": session_id,
            "turn_id": turn_id,
            "model": model_used,
            "elapsed_s": elapsed,
            "done": True,
        }

        if sse_started:
            _sse_write(result_payload)
            return None
        return self._send_json(200, result_payload)

    # ---- /agent/run ----
    def _handle_agent_run(self, body: dict) -> None:
        session_id = str(body.get("session_id") or f"agent-{uuid.uuid4().hex}")
        goal = str(body.get("goal") or body.get("prompt") or "").strip()
        if not goal:
            return self._send_json(400, {"error": "missing goal"})
        mode = str(body.get("mode") or "auto").lower()
        if mode not in ("auto", "review"):
            mode = "auto"
        max_rounds = int(body.get("max_rounds") or 8)
        try:
            result = _run_agent_goal(session_id, goal, mode=mode, max_rounds=max_rounds)
            return self._send_json(200, result)
        except Exception as e:
            _audit(
                {"event": "agent_run_error", "session_id": session_id, "error": str(e)}
            )
            return self._send_json(500, {"error": str(e), "session_id": session_id})

    # ---- /agent/chat ----
    def _handle_agent_chat(self, body: dict) -> None:
        session_id = str(body.get("session_id") or f"agent-{uuid.uuid4().hex}")
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return self._send_json(400, {"error": "missing prompt"})
        with _agent_lock:
            sess = _agent_sessions.setdefault(
                session_id, {"messages": [], "tab_id": None, "url": "", "round": 0}
            )
        page_context = {}
        try:
            cdp = CdpClient()
            page_context = cdp.read_page()
        except Exception:
            pass
        try:
            reply, actions, model = _agent_chat(
                session_id, prompt, page_context, sess["messages"]
            )
            sess["messages"].extend(
                [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": reply},
                ]
            )
            # If the model produced actions, queue them for extension/CDP execution.
            if actions:
                _queue_actions(session_id, actions)
            return self._send_json(
                200,
                {
                    "reply": reply,
                    "actions": actions,
                    "model": model,
                    "session_id": session_id,
                    "status": "ok",
                },
            )
        except Exception as e:
            return self._send_json(500, {"error": str(e), "session_id": session_id})

        # ---- /extension/classify_domain ----

    def _handle_classify(self, body: dict) -> None:
        url = str(body.get("url") or "")
        host = ""
        try:
            from urllib.parse import urlparse

            host = urlparse(url).hostname or ""
        except Exception:
            pass
        category = "unknown"
        low = host.lower()
        if any(
            k in low
            for k in ("indeed.", "ziprecruiter.", "linkedin.", "lever.", "greenhouse.")
        ):
            category = "job_board"
        elif any(k in low for k in ("docs.google.", "drive.google.", "sheets.google.")):
            category = "drive"
        elif any(k in low for k in ("mail.google.", "outlook.", "yahoo.com/mail")):
            category = "email"
        return self._send_json(200, {"ok": True, "host": host, "category": category})

    # ---- /extension/resolve_local_file ----
    def _handle_resolve_file(self, body: dict) -> None:
        hint = str(body.get("hint") or body.get("path") or "")
        ok, resolved = _safe_local_path(hint)
        if not ok:
            return self._send_json(200, {"ok": False, "error": resolved})
        if not os.path.exists(resolved):
            return self._send_json(
                200, {"ok": False, "error": f"not found: {resolved}"}
            )
        return self._send_json(
            200,
            {
                "ok": True,
                "path": resolved,
                "size": os.path.getsize(resolved),
                "is_file": os.path.isfile(resolved),
            },
        )

    # ---- /extension/read_local_file ----
    def _handle_read_file(self, body: dict) -> None:
        path = str(body.get("path") or "")
        ok, resolved = _safe_local_path(path)
        if not ok:
            return self._send_json(200, {"ok": False, "error": resolved})
        if not os.path.isfile(resolved):
            return self._send_json(200, {"ok": False, "error": "not a file"})
        max_bytes = int(body.get("max_bytes") or 65536)
        try:
            with open(resolved, "rb") as f:
                data = f.read(max_bytes)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "path": resolved,
                    "bytes": len(data),
                    "text": data.decode("utf-8", errors="replace"),
                },
            )
        except Exception as e:
            return self._send_json(200, {"ok": False, "error": str(e)})

    # ---- /reentry/* ----
    def _handle_reentry(self, path: str, body: dict) -> None:
        if not _REENTRY_OK:
            return self._send_json(503, {"error": "reentry_client not available"})
        tool = path.split("/reentry/", 1)[-1].rstrip("/")
        if tool not in _reentry.TOOL_MAP:
            return self._send_json(
                404,
                {
                    "error": f"unknown reentry tool '{tool}'",
                    "available": list(_reentry.TOOL_MAP),
                },
            )
        try:
            # session_id is a bridge concern, not a reentry-desk argument
            session_id = str(body.get("session_id") or "default")
            tool_body = {k: v for k, v in body.items() if k != "session_id"}

            result = _reentry.call(tool, **tool_body)
            _audit({"event": "reentry_tool", "tool": tool, "args": tool_body})

            response: dict = {"ok": True, "tool": tool, "result": result}

            # fill_form: build a BROWSER_FILL_FORM action and push it to the
            # session queue so the extension can auto-fill the visible form.
            if tool == "fill_form" and not result.startswith("[reentry-desk error]"):
                action = _build_fill_form_action(result, session_id)
                if action:
                    with _queue_lock:
                        bucket = _action_queue.setdefault(session_id, [])
                        overflow = max(0, len(bucket) + 1 - _QUEUE_MAX_PER_SESSION)
                        if overflow:
                            del bucket[:overflow]
                        bucket.append(action)
                    with _action_session_lock:
                        _action_session_map[action["id"]] = session_id
                    _audit(
                        {
                            "event": "reentry_fill_queued",
                            "session_id": session_id,
                            "action_id": action["id"],
                            "form": action.get("_form"),
                            "client_id": action.get("_client_id"),
                        }
                    )
                    response["fill_queued"] = True
                    response["action_id"] = action["id"]
                    response["session_id"] = session_id

            return self._send_json(200, response)
        except TypeError as e:
            return self._send_json(400, {"error": f"bad arguments for '{tool}': {e}"})
        except Exception as e:
            _audit({"event": "reentry_error", "tool": tool, "error": str(e)})
            return self._send_json(500, {"error": str(e)})

    # ---- /tool/find ----
    def _handle_tool_find(self, body: dict) -> None:
        query = str(body.get("query") or "")
        results: list[dict] = []
        # Simple bounded find under ~/scripts and ~/Desktop
        roots = [os.path.expanduser("~/scripts"), os.path.expanduser("~/Desktop")]
        for root in roots:
            for dirpath, _, filenames in os.walk(root):
                for name in filenames:
                    if query.lower() in name.lower():
                        results.append({"path": os.path.join(dirpath, name)})
                        if len(results) >= 50:
                            break
                if len(results) >= 50:
                    break
        return self._send_json(200, {"ok": True, "results": results})

    # ---- /tool/describe_step ----
    def _handle_describe_step(self, body: dict) -> None:
        return self._send_json(
            200,
            {
                "ok": True,
                "summary": str(body.get("step") or "(no step)")[:200],
            },
        )


# ── AGENTIC SENSEI — CDP-driven autonomous browser agent ────────────────────
# Appended to sensei_bridge.py before serve().
# Provides:
#   - POST /agent/run {session_id?, goal, mode?="auto", max_rounds?=8}
#   - Persistent conversation memory per session
#   - Native Chrome tab control via CDP on http://127.0.0.1:9222
#   - Cloud-escalation for hard reasoning, local 7B for fast steps
#   - Falls back to extension queue when CDP is unavailable
# ───────────────────────────────────────────────────────────────────────────

import urllib.request

_CDP_WS_TIMEOUT = 30.0
_CDP_HTTP_TIMEOUT = 8.0

# Per-session agent state: {session_id: {messages: [...], tab_id: str|None, url: str, ...}}
_agent_sessions: dict[str, dict] = {}
_agent_lock = threading.Lock()


def _cdp_json_rpc(
    ws_url: str,
    method: str,
    params: dict | None = None,
    timeout: float = _CDP_WS_TIMEOUT,
) -> dict:
    """Send one CDP command over WebSocket and return the result."""
    import websockets.sync.client as wsc

    req_id = int(time.time() * 1000000) % 0x7FFFFFFF
    payload = {"id": req_id, "method": method, "params": params or {}}
    with wsc.connect(ws_url, close_timeout=2, open_timeout=timeout) as ws:
        ws.send(json.dumps(payload))
        while True:
            msg = json.loads(ws.recv(timeout=timeout))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})


class CdpClient:
    """Minimal Chrome DevTools Protocol client."""

    def __init__(self, cdp_base: str = "http://127.0.0.1:9222"):
        self.cdp_base = cdp_base.rstrip("/")
        self._pages: list[dict] = []
        self._ws_url: str | None = None

    def _get_pages(self) -> list[dict]:
        req = urllib.request.Request(f"{self.cdp_base}/json", method="GET")
        with urllib.request.urlopen(req, timeout=_CDP_HTTP_TIMEOUT) as res:
            return json.loads(res.read().decode())

    def _find_or_create_page(self, url: str | None = None) -> dict:
        pages = self._get_pages()
        # Prefer an existing page with a real https? url if not asking for newtab.
        for p in pages:
            if p.get("type") == "page":
                if url and p.get("url") == url:
                    return p
                if not url and re.match(r"^https?://", p.get("url", "")):
                    return p
        # Create a new tab.
        target_url = url or "about:blank"
        req = urllib.request.Request(
            f"{self.cdp_base}/json/new?{urllib.parse.urlencode({'': target_url})[1:]}",
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=_CDP_HTTP_TIMEOUT) as res:
            return json.loads(res.read().decode())

    def open(self, url: str) -> str:
        page = self._find_or_create_page()
        self._ws_url = page.get("webSocketDebuggerUrl")
        if not self._ws_url:
            raise RuntimeError("page has no webSocketDebuggerUrl")
        # Enable required domains.
        _cdp_json_rpc(self._ws_url, "Runtime.enable")
        _cdp_json_rpc(self._ws_url, "Page.enable")
        _cdp_json_rpc(self._ws_url, "DOM.enable")
        # Navigate.
        _cdp_json_rpc(self._ws_url, "Page.navigate", {"url": url})
        time.sleep(0.8)  # basic settle
        return page.get("id", "")

    def evaluate(self, expression: str) -> dict:
        if not self._ws_url:
            raise RuntimeError("not connected")
        return _cdp_json_rpc(
            self._ws_url,
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )

    def read_page(self) -> dict:
        expr = r"""
        (function(){
            const body = document.body ? document.body.innerText : '';
            const title = document.title || '';
            const url = location.href;
            const inputs = Array.from(document.querySelectorAll('input, textarea, select'))
                .slice(0, 80)
                .map(el => ({
                    tag: el.tagName.toLowerCase(),
                    type: el.type || '',
                    name: el.name || '',
                    id: el.id || '',
                    placeholder: el.placeholder || '',
                    ariaLabel: el.getAttribute('aria-label') || '',
                    selector: el.tagName.toLowerCase() +
                        (el.id ? '#'+el.id : '') +
                        (el.name ? '[name="'+el.name+'"]' : '') +
                        (el.className ? '.'+el.className.split(/\s+/).slice(0,2).join('.') : '')
                }));
            const links = Array.from(document.querySelectorAll('a, button'))
                .slice(0, 40)
                .map(el => ({
                    tag: el.tagName.toLowerCase(),
                    text: (el.innerText || el.value || '').slice(0, 80),
                    selector: el.tagName.toLowerCase() +
                        (el.id ? '#'+el.id : '') +
                        (el.className ? '.'+el.className.split(/\s+/).slice(0,2).join('.') : '')
                }));
            return {title, url, body: body.slice(0, 8000), inputs, links};
        })()
        """
        res = self.evaluate(expr)
        return res.get("result", {}).get("value", {}) or {}

    def click(self, selector: str) -> dict:
        expr = f"""
        (function(){{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return {{ok: false, error: 'not found'}};
            el.scrollIntoView({{block: 'center'}});
            const rect = el.getBoundingClientRect();
            el.click();
            return {{ok: true, selector: {json.dumps(selector)}, x: rect.x, y: rect.y}};
        }})()
        """
        return self.evaluate(expr)

    def fill(self, selector: str, value: str) -> dict:
        expr = f"""
        (function(){{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return {{ok: false, error: 'not found'}};
            el.scrollIntoView({{block: 'center'}});
            el.focus();
            if (el.tagName === 'SELECT') {{
                el.value = {json.dumps(value)};
            }} else {{
                el.value = {json.dumps(value)};
            }}
            el.dispatchEvent(new Event('input', {{bubbles: true}}));
            el.dispatchEvent(new Event('change', {{bubbles: true}}));
            return {{ok: true, selector: {json.dumps(selector)}, value: {json.dumps(value)}}};
        }})()
        """
        return self.evaluate(expr)

    def submit(self, selector: str) -> dict:
        expr = f"""
        (function(){{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return {{ok: false, error: 'not found'}};
            el.scrollIntoView({{block: 'center'}});
            if (el.requestSubmit) el.requestSubmit(); else el.submit();
            return {{ok: true, selector: {json.dumps(selector)}}};
        }})()
        """
        return self.evaluate(expr)

    def screenshot(self) -> str:
        if not self._ws_url:
            raise RuntimeError("not connected")
        res = _cdp_json_rpc(self._ws_url, "Page.captureScreenshot")
        return res.get("data", "")


# ── Agent prompt & reasoning ───────────────────────────────────────────────

_AGENT_SYSTEM_PROMPT = """You are Sensei, an autonomous browser agent. You control Chrome directly. You can hold detailed, multi-turn conversations to gather the information needed to fill forms, applications, and documents.

RULES:
1. If you need information the user has not given you (name, email, phone, address, work history, etc.), ASK in a conversational way. Do not guess. Do not use placeholders.
2. When you have enough information, take browser actions: BROWSER_NAV, BROWSER_CLICK, BROWSER_FILL, BROWSER_SUBMIT, BROWSER_READ.
3. After each action you will receive the updated page state. Use it to decide the next step.
4. Keep replies concise but informative. When asking for missing info, ask one or a few related questions at a time — not a giant list.
5. For multi-step forms, proceed field by field if needed. Confirm before submitting anything sensitive (payments, final applications, deletes).
6. Use DONE: only when the goal is fully achieved or you are stuck waiting on user input.

DIRECTIVES (emit exactly, one per line):
BROWSER_NAV: <url>
BROWSER_CLICK: <selector>
BROWSER_FILL: <selector> :: <value>
BROWSER_SUBMIT: <form-selector>
BROWSER_READ
ASK: <question or request for missing info>
DONE: <summary>
"""


def _agent_select_model(prompt: str, has_screenshot: bool = False) -> str:
    """Route: vision -> vision model; simple/fast -> local 7B; hard reasoning -> cloud free.
    2026-09-06: local is off (LOCAL_TOOLS_ENABLED=False) until more RAM is
    available, so the "simple/fast -> local" leg is disabled and everything
    non-vision goes cloud regardless of the hard-keyword check."""
    if has_screenshot:
        return VISION_MODEL
    if not LOCAL_TOOLS_ENABLED:
        return f"opencode-free/{_OPENCODE_FREE_MODEL}"
    # Use cloud for questions that look like they need deep reasoning / form strategy.
    hard_keywords = r"\b(application|apply|form|strategy|plan|document|resume|cover\s+letter|explain|why|compare|choose|decide)\b"
    if re.search(hard_keywords, prompt, re.IGNORECASE):
        return f"opencode-free/{_OPENCODE_FREE_MODEL}"
    return DEFAULT_MODEL


def _agent_chat(
    session_id: str, prompt: str, page_context: dict, history: list[dict]
) -> tuple[str, list[dict], str]:
    """Run one agent chat turn. Returns (reply_text, actions, model_used)."""
    msgs = [{"role": "system", "content": _AGENT_SYSTEM_PROMPT}]
    # Keep last 12 messages to give the model conversation memory without blowing context.
    msgs.extend(history[-12:])
    ctx_text = ""
    if page_context:
        ctx_text = json.dumps(page_context, separators=(",", ":"), ensure_ascii=False)[
            :8000
        ]
    user_text = prompt
    if ctx_text:
        user_text = f"[PAGE_STATE]\n{ctx_text}\n\n[USER/GOAL]\n{prompt}"
    msgs.append({"role": "user", "content": user_text})

    model = _agent_select_model(prompt)
    try:
        if model.startswith("opencode-free/"):
            resp = _opencode_free_chat_tools(msgs, timeout=CLOUD_TOOLS_TIMEOUT)
            choice = (resp.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            text = (msg.get("content") or "").strip()
            actions = _tool_calls_to_actions(msg.get("tool_calls") or [])
            return text, actions, model
        resp = _ollama_chat(model, msgs, timeout=120.0)
        text = (resp.get("message") or {}).get("content") or ""
        actions, _ = parse_directives(text)
        return text, actions, model
    except Exception as e:
        _audit({"event": "agent_chat_error", "session_id": session_id, "error": str(e)})
        raise


def _execute_action_cdp(cdp: CdpClient, action: dict) -> dict:
    kind = action.get("kind", "")
    target = action.get("target", "")
    value = action.get("value", "")
    try:
        if kind == "BROWSER_NAV":
            cdp.open(target)
            return {"ok": True, "navigated": target}
        if kind == "BROWSER_CLICK":
            return cdp.click(target)
        if kind == "BROWSER_FILL":
            return cdp.fill(target, value)
        if kind == "BROWSER_SUBMIT":
            return cdp.submit(target)
        if kind == "BROWSER_READ":
            return {"ok": True, "page": cdp.read_page()}
        return {"ok": False, "error": f"unsupported kind {kind}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _is_human_gate(action: dict, reply: str) -> bool:
    """Returns True if this action should pause for human approval."""
    if action.get("kind") == "ASK":
        return True
    text = (reply or "").lower()
    gate_words = [
        "payment",
        "purchase",
        "checkout",
        "password",
        "credit card",
        "ssn",
        "social security",
        "submit application",
        "final",
        "delete",
    ]
    if any(w in text for w in gate_words):
        return True
    return False


def _run_agent_goal(
    session_id: str, goal: str, mode: str = "auto", max_rounds: int = 8
) -> dict:
    """Main autonomous loop. Returns a status dict."""
    with _agent_lock:
        sess = _agent_sessions.setdefault(
            session_id, {"messages": [], "tab_id": None, "url": "", "round": 0}
        )
    sess["messages"].append({"role": "user", "content": goal})

    cdp: CdpClient | None = None
    chrome_ok = False
    try:
        cdp = CdpClient()
        # Actually ping CDP before claiming we have a browser.
        cdp._get_pages()
        chrome_ok = True
    except Exception as e:
        _audit(
            {
                "event": "agent_cdp_unavailable",
                "session_id": session_id,
                "error": str(e),
            }
        )

    if not chrome_ok:
        # Do not hallucinate. Without CDP / an open browser we cannot act.
        # Queue a BROWSER_NAV action so the extension can execute it when the
        # user opens Chrome, and report waiting status honestly.
        nav_action = None
        url = _extract_url_from_goal(goal)
        if url:
            nav_action = {
                "kind": "BROWSER_NAV",
                "target": url,
                "value": "",
                "status": "ready",
            }
            _queue_actions(session_id, [nav_action])
        return {
            "ok": True,
            "session_id": session_id,
            "round": 0,
            "status": "waiting_for_chrome",
            "reply": "Chrome is not open right now. Open Chrome and I'll run this goal. I've queued the first navigation step so the extension can pick it up.",
            "queued_action": nav_action,
            "model": DEFAULT_MODEL,
        }

    round_num = 0
    final_reply = ""
    last_actions: list[dict] = []
    while round_num < max_rounds:
        round_num += 1
        sess["round"] = round_num
        # Build page_context from CDP if available.
        page_context: dict = {}
        if cdp:
            try:
                page_context = cdp.read_page()
                sess["url"] = page_context.get("url", sess["url"])
            except Exception as e:
                page_context = {"error": str(e)}
        try:
            reply, actions, model = _agent_chat(
                session_id,
                goal if round_num == 1 else "Continue.",
                page_context,
                sess["messages"],
            )
        except Exception as e:
            return {
                "ok": False,
                "session_id": session_id,
                "error": f"chat failed: {e}",
                "round": round_num,
            }

        final_reply = reply
        sess["messages"].append({"role": "assistant", "content": reply})
        last_actions = actions

        # Filter to executable actions and check human gates.
        exec_actions = []
        for a in actions:
            if a.get("kind") in (
                "BROWSER_NAV",
                "BROWSER_CLICK",
                "BROWSER_FILL",
                "BROWSER_SUBMIT",
                "BROWSER_READ",
            ):
                if mode != "auto" or _is_human_gate(a, reply):
                    # In review mode or on sensitive actions, queue to extension for approval.
                    _queue_actions(session_id, [a])
                    return {
                        "ok": True,
                        "session_id": session_id,
                        "round": round_num,
                        "status": "waiting_for_approval",
                        "reply": reply,
                        "queued_action": a,
                        "model": model,
                    }
                exec_actions.append(a)

        if not exec_actions:
            if any(a.get("kind") == "ASK" for a in actions):
                return {
                    "ok": True,
                    "session_id": session_id,
                    "round": round_num,
                    "status": "needs_info",
                    "reply": reply,
                    "model": model,
                }
            if any(a.get("kind") == "DONE" for a in actions) or not actions:
                return {
                    "ok": True,
                    "session_id": session_id,
                    "round": round_num,
                    "status": "done",
                    "reply": reply,
                    "model": model,
                }

        # Execute via CDP.
        results = []
        for a in exec_actions:
            if cdp:
                result = _execute_action_cdp(cdp, a)
            else:
                # No CDP: queue to extension and stop (it will execute when panel is open).
                _queue_actions(session_id, [a])
                return {
                    "ok": True,
                    "session_id": session_id,
                    "round": round_num,
                    "status": "queued_to_extension",
                    "reply": reply,
                    "queued_action": a,
                    "model": model,
                }
            results.append({"action": a, "result": result})
            _audit(
                {
                    "event": "agent_action",
                    "session_id": session_id,
                    "round": round_num,
                    "action": a,
                    "result": result,
                }
            )
            if not result.get("ok"):
                break

        # Continue loop with results summary as the next user message.
        summary = (
            "[ACTION_RESULTS]\n"
            + json.dumps(results, separators=(",", ":"), ensure_ascii=False)[:4000]
        )
        sess["messages"].append({"role": "user", "content": summary})
        goal = "Continue."

    return {
        "ok": True,
        "session_id": session_id,
        "round": round_num,
        "status": "max_rounds",
        "reply": final_reply,
        "last_actions": last_actions,
    }


def _extract_url_from_goal(goal: str) -> str | None:
    """Best-effort: turn a natural-language goal into a concrete URL.
    Handles direct URLs, 'go to paypal.com', and search queries."""
    g = (goal or "").strip()
    if not g:
        return None

    # 1. Explicit URL anywhere in the goal.
    url_m = re.search(r"https?://[^\s]+", g)
    if url_m:
        return url_m.group(0)

    low = g.lower()

    # 2. 'go to paypal.com' / 'navigate to paypal.com'
    nav_m = re.search(
        r"\b(?:go to|navigate to|open|visit)\s+([a-zA-Z0-9][a-zA-Z0-9\-.]+(?:\.[a-zA-Z]{2,})?)\b",
        g,
        re.I,
    )
    if nav_m:
        host = nav_m.group(1).strip()
        if host and not re.match(r"^(http|file|chrome|about|data)$", host, re.I):
            return f"https://{host}"

    # 3. Search intent: extract quoted query, otherwise strip filler and search.
    if not re.search(r"\b(search|google|look up|look-up|lookup|find me|query)\b", low):
        return None

    m = re.search(r'["\']([^"\']+)["\']', g)
    if m:
        query = m.group(1).strip()
        if query:
            return "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)

    # Strip leading and trailing filler. Work on lowercase indices but slice original.
    strip_patterns = [
        # leading
        r"^\s*(?:do\s+a\s+)?(?:google\s+)?search(?:\s*,?\s+web\s+scrape)?(?:\s*,?\s+whatever\s+you\s+need\s+to\s+do)?(?:\s+for)?\s*",
        r"^\s*(?:search|google)\s+(?:for\s+|me\s+(?:for\s+)?|on\s+)?\s*",
        r"^\s*(?:look\s*up|find(?:\s+me)?|query)\s+(?:for\s+|on\s+google\s+)?\s*",
        r"^\s*(?:can\s+you|could\s+you|will\s+you|please|i\s+(?:want|need|would\s+like)\s+(?:you\s+to\s+)?)\s*",
        r"^\s*(?:do\s+a|let\'s|let\s+us)\s+",
        # trailing
        r"\s*(?:on\s+google|via\s+google|using\s+google|web\s+scrape|whatever\s+you\s+need\s+to\s+do)\s*$",
        r"[,;:]?\s*[\U0001F300-\U0001FAFF]+\s*$",  # trailing emojis
    ]
    query = g
    for pat in strip_patterns:
        new_query = re.sub(pat, "", query, flags=re.IGNORECASE).strip()
        if new_query:
            query = new_query
    if not query:
        query = g
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)


def _queue_actions(session_id: str, actions: list[dict]) -> None:
    stamped = []
    for a in actions:
        a2 = dict(a)
        a2.setdefault("id", uuid.uuid4().hex)
        a2["queued_ts"] = time.time()
        a2["status"] = "queued"
        a2["_session_id"] = session_id
        stamped.append(a2)
    with _queue_lock:
        bucket = _action_queue.setdefault(session_id, [])
        overflow = max(0, (len(bucket) + len(stamped)) - _QUEUE_MAX_PER_SESSION)
        if overflow:
            del bucket[:overflow]
        bucket.extend(stamped)
    with _action_session_lock:
        for a2 in stamped:
            _action_session_map[a2["id"]] = session_id


# Wire /agent/run into Handler.do_POST (called by patching the method).
def serve() -> int:
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    sys.stderr.write(f"[bridge] listening on http://{HOST}:{PORT}\n")
    sys.stderr.write(
        f"[bridge] default_model={DEFAULT_MODEL} vision_model={VISION_MODEL}\n"
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
