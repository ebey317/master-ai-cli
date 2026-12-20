# Master AI CLI Changelog

## 0.0.1 — first version point

The first tagged version. Versions move in tiny steps: 0.0.1 now, 0.0.2 about ten
thousand commits later. The number lives in one place, `pyproject.toml`;
`master_ai.py --version` (or `-v`) reads it there and prints it without starting
the chat window. The "1.0" section below is the feature list that came before the
first version point.

## 1.0 — what's new

### Long jobs that finish
- **Up to 300 steps** (`MASTER_AI_MAX_STEPS`, default 300) — was 60.
- **Context trimming instead of stopping** — when the conversation fills up, older tool output is trimmed to its start and end, and the job carries on.
- **Patient retries** — when the model returns nothing, it is retried with growing waits (3s, 10s, 30s, 60s, 120s) instead of failing.
- **Repeat guard** — a job repeating the same action with the same result 5 times is stopped.

### Faster, clearer chat
- **7ms redraws** — chat redraw speedup so output streams smoothly.
- **Grouped `/help`** — commands organized by purpose (Getting Started, Talking to AI, Managing Tasks, Memory & Projects, Working with Files, Git, Sessions, System & Settings, Voice, Navigation, Controls, Recovery, Exit), with an exhaustive A–Z reference at the end.
- **Usable-only model picker** — hides non-chat model IDs (embeddings, `*-decision*`, `jev-*`) and `contributor` IDs (they train on request data) from the OpenCode Go catalog.

### First-run experience
- **Plain-word setup errors** — missing or rejected keys say what happened and the exact next step, no tracebacks.

### Tahuti run card
- **Step count** — shows how many steps the job has taken.
- **Allow-reads** — explicit read permission before accessing files.
- **STOP** — stops the job at any time.
- **File cards show the change** — diffs are visible on the card.
- **A "no" sticks** — a refused change is not asked again.

## Earlier changes

See `CHANGES.md` for the full project history.
