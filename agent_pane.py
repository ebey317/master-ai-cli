"""Agent-pane mode: a Master AI that another program (Tahuti) talks to.

On when MASTER_AI_AGENT_DIR is set. The program drops a message file in
<dir>/inbox, it is typed into this session's own input queue (never as tmux
keystrokes), and once Sensei is back at its idle prompt the reply is written to
<dir>/outbox under the same name. A <dir>/stop file cancels the work in hand.
The conversation is kept in <dir>/history.json
so it survives restarts.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

CARD = Path(__file__).resolve().parent / "ninja" / "avatar_approval.py"
KEEP_MESSAGES = 40
MAX_MESSAGE_CHARS = 8000
MAX_RUNS_PER_REQUEST = 2

_idle = threading.Event()
_pending: dict[str, Any] | None = None
_lock = threading.Lock()
_runs: dict[str, int] = {}
_denied: set[str] = set()


def directory() -> Path:
    return Path(os.environ["MASTER_AI_AGENT_DIR"]).expanduser()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def restore(history: list) -> int:
    """Put the earlier conversation back into `history`."""
    try:
        saved = json.loads((directory() / "history.json").read_text(encoding="utf-8"))
        turns = [
            {"role": m["role"], "content": m["content"]}
            for m in saved
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return 0
    history.extend(turns)
    return len(turns)


def idle(history: list) -> None:
    """Sensei is about to wait for input: answer the pending message, save."""
    global _pending
    with _lock:
        pending, _pending = _pending, None
    turns = [
        {"role": m.get("role"), "content": str(m.get("content"))[:MAX_MESSAGE_CHARS]}
        for m in history
        if m.get("role") in ("user", "assistant") and m.get("content")
    ]
    _write_json(directory() / "history.json", turns[-KEEP_MESSAGES:])
    if pending:
        new = [
            str(m.get("content") or "")
            for m in history
            if m.get("role") == "assistant" and id(m) not in pending["seen"]
        ]
        reply = next((text for text in reversed(new) if text.strip()), "")
        if pending.get("stopped"):
            reply = "Stopped."
        _write_json(directory() / "outbox" / pending["name"], {"reply": reply})
    _idle.set()


def busy() -> None:
    """A new request is starting."""
    _idle.clear()
    _runs.clear()
    _denied.clear()


def _same_command(cmd: str) -> str:
    return " ".join(cmd.replace("2>&1", " ").split())


def denied(cmd: str) -> None:
    _denied.add(_same_command(cmd))


def repeat_refusal(cmd: str) -> tuple[str, bool] | None:
    """Count one attempt at `cmd`. Returns (why it must not be asked again,
    whether the model keeps insisting and the request should be cut off)."""
    key = _same_command(cmd)
    _runs[key] = _runs.get(key, 0) + 1
    if key in _denied:
        why = "the user already said no to this exact command"
    elif _runs[key] > MAX_RUNS_PER_REQUEST:
        why = f"this exact command already ran {MAX_RUNS_PER_REQUEST} times"
    else:
        return None
    why += ". Do not send it again: tell the user what happened and what would fix it."
    return why, _runs[key] > MAX_RUNS_PER_REQUEST + 1


def deliver_one(history: list, put: Callable[[str], None]) -> bool:
    """Hand the oldest inbox message to Sensei, only while it sits idle."""
    global _pending
    if not _idle.is_set():
        return False
    waiting = sorted(
        (directory() / "inbox").glob("*.json"), key=lambda p: p.stat().st_mtime
    )
    if not waiting:
        return False
    path = waiting[0]
    try:
        text = " ".join(
            str(json.loads(path.read_text(encoding="utf-8"))["text"]).split()
        )
    except (OSError, ValueError, KeyError, TypeError):
        text = ""
    # Removing the file is the sender's proof of delivery.
    path.unlink(missing_ok=True)
    if not text:
        return False
    _runs.clear()
    _denied.clear()
    with _lock:
        _pending = {"name": path.name, "seen": {id(m) for m in history}}
    _idle.clear()
    print(f"\n  🎙  {text}")
    put(text)
    return True


def approval_card(what: str, answer: Callable[[bool], None]) -> Callable[[], None]:
    """Put a waiting question on screen as a card. Nobody watches this pane.

    `answer` is called only for a real tap: True for "Approve once", False for
    "Deny". A card that fails or is closed answers nothing, so the question
    stays open in the pane. Returns a function that takes the card down.
    """
    try:
        card = subprocess.Popen(
            ["/usr/bin/python3", str(CARD), "--ask", "--once"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")},
        )
        assert card.stdin is not None and card.stdout is not None  # both PIPE
        card.stdin.write(f"TAHUTI wants your okay:\n\n{what}")
        card.stdin.close()
        output = card.stdout
    except OSError as exc:
        print(f"  approval card unavailable: {exc}")
        return lambda: None
    closed = threading.Event()

    def _wait() -> None:
        verdict = output.read().strip()
        card.wait()
        if not closed.is_set() and card.returncode == 0 and verdict in ("once", "deny"):
            if verdict == "deny":
                denied(what)
            answer(verdict == "once")

    threading.Thread(target=_wait, daemon=True).start()

    def _close() -> None:
        closed.set()
        if card.poll() is None:
            card.terminate()

    return _close


def check_stop(cancel: Callable[[], None]) -> bool:
    """Act on a stop request, repeating until Sensei is back at its prompt (the
    model may raise another question before the interrupt lands)."""
    flag = directory() / "stop"
    if not flag.exists():
        return False
    if _idle.is_set():
        flag.unlink(missing_ok=True)
        return False
    with _lock:
        if _pending:
            _pending["stopped"] = True
    cancel()
    return True


def start(
    history: list, get_queue: Callable[[], Any], cancel: Callable[[], None]
) -> None:
    """Watch the inbox in the background."""
    (directory() / "inbox").mkdir(parents=True, exist_ok=True)
    # A message left over from before this start is stale: never replay it.
    for old in (directory() / "inbox").glob("*.json"):
        old.unlink(missing_ok=True)
    (directory() / "stop").unlink(missing_ok=True)

    def _watch() -> None:
        while True:
            try:
                if check_stop(cancel):
                    time.sleep(1.0)
                    continue
                queue = get_queue()
                if queue is not None:
                    deliver_one(history, queue.put)
            except Exception as exc:  # the watcher must outlive one bad file
                print(f"  agent inbox error: {exc}")
            time.sleep(0.3)

    threading.Thread(target=_watch, daemon=True).start()
