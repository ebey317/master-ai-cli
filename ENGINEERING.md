# Master AI — Engineering Narrative

*A portfolio piece for reviewers and hiring managers. This is the "how it works and why it's hard" story, written for someone who has never met the author.*

---

## What this is

Master AI is a **local-first AI agent runtime** built from scratch in Python — no LangChain, no framework wrapper. It implements the full stack of a modern AI agent:

- **Agent loop** — `orchestration.py` drives a handle → orchestrate cycle with a server-authoritative loop-termination state machine (runaway-loop protection).
- **Tool dispatch** — `dispatch.py` parses model replies into typed actions with schema validation. A malformed or untrusted action is blocked and logged, never executed.
- **Model routing** — `routing.py` / `router.py` select between local Ollama and cloud providers (OpenRouter, Groq, Gemini, Anthropic, OpenAI) by task, cost, speed, and availability — with tiered fallback.
- **Context compaction** — `context.py` summarizes and compacts sessions so a long job survives a full conversation buffer instead of dying.
- **Memory** — `session_store.py` + cross-session persistence for projects, preferences, and user context.
- **Safety** — `approval_queue.py` gates destructive actions; irreversible-action heuristics + a privacy-cloud guard fail closed by default.
- **MCP** — a real Model Context Protocol client *and* server (`sensei_mcp_client.py`, `sensei_mcp_server.py`), stdio + SSE, JSON-RPC, schema-validated.
- **Browser automation** — Chrome extension + CDP wiring + native messaging host, form filling, file uploads, screenshot parsing.
- **Voice + vision** — STT/TTS servers and image understanding (LLaVA).
- **Subagents** — specialized workers (code review, file discovery, test execution, spend tracking) registered and dispatched.
- **Multi-user** — isolated per-user memory and config (up to 4 profiles).

Two surfaces share one brain: **Sensei** (terminal/TUI agent) and **Pupil** (browser side panel).

---

## The hard problems, in engineering terms

### 1. Monolith → modules without breaking a 23k-line runtime

The original agent was a single `master_ai.py` file. As it grew, the maintainer split it into `orchestration`, `dispatch`, `context`, `routing`, `runtime_state`, `session_store`, and `validation_gate` — while the symlinked entry point (`~/scripts/master_ai.py`) had to keep resolving sibling imports across different invocation contexts (direct script, `python -c`, and the Pupil HTTP service). The fix: `from __future__ import annotations` (lazy annotations, so a forward reference can't crash import) plus explicit sys.path handling for the symlink case.

This is the kind of refactor that separates "wrote some scripts" from "shipped and maintained a real system."

### 2. Context compaction that survives a 300-step job

A single request can run up to 300 tool steps (3-hour limit). When the conversation buffer fills, older tool output is trimmed and the job *carries on* instead of stopping. Retry with backoff when the model returns empty; stop a job that repeats the same action with the same result. Idle auto-compaction keeps a long-lived session from silently degrading.

### 3. Human-in-the-loop safety that fails closed

Anything destructive (delete, system modification, spend) goes through an approval queue. Permission modes (`default`, `acceptEdits`, `plan`, `auto`, `bypassPermissions`) let the operator choose risk level. Untrusted model output is blocked at the typed-dispatch layer, not trusted and checked later. Unattended operation fails closed — no human present means no irreversible action.

### 4. Routing across heterogeneous providers with graceful degradation

The runtime is offline-first: local Ollama by default, escalating to cloud only when a task needs it or local is unavailable. A dead provider doesn't kill the session — it falls back across tiers (the "Closed-Loop Agent Framework" / CLAF layer).

### 5. MCP, not a hand-rolled tool API

Rather than invent a bespoke tool protocol, it speaks Model Context Protocol — stdio and SSE, JSON-RPC, schema-validated — so third-party servers register with `mcp add <server>` and work immediately.

---

## Why it matters for a hiring decision

Most "I built an AI thing" projects are a thin prompt wrapper around one vendor's API. This is the opposite: the *infrastructure* — loop, routing, memory, safety, protocol interop, browser/voice/vision I/O — is hand-built and running daily on real hardware.

The skills demonstrated, in reviewer vocabulary:

- **Agent engineering** — loop design, tool-use routing, model fallback chains
- **Context/window management** — compaction, summarization, session persistence
- **Safety & alignment** — human-in-the-loop approval, fail-closed defaults, output validation
- **Systems integration** — MCP, CDP/browser automation, STT/TTS, systemd services
- **Software engineering** — large-refactor discipline, ~140-file test suite, symlink-safe module loading

---

## By the numbers

| Metric | Count |
|---|---|
| Python files | ~197 |
| Core runtime (`master_ai.py`) | ~22.6K lines |
| Total Python lines | ~99,000 |
| Test files | ~140 |
| Tracked files | ~539 |
