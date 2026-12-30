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
import shlex
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The card program is Master AI's own unless the product that launched this
# pane names another (Tahuti passes its one-box card here). It must speak the
# same protocol: card text on stdin, one word -- once / deny / reads -- on stdout.
CARD = Path(
    os.environ.get("MASTER_AI_APPROVAL_CARD")
    or Path(__file__).resolve().parent / "ninja" / "avatar_approval.py"
)
KEEP_MESSAGES = 40
MAX_MESSAGE_CHARS = 8000
MAX_RUNS_PER_REQUEST = 2
CAPTION = Path.home() / ".config" / "ai-controller" / "tahuti_caption.json"
PULSE_PID = Path("/tmp/tahuti-pulse.pid")
# The voice side stops waiting after this long; past it, the card must tell.
LONG_JOB_S = 140.0

_LOOK_ONLY = frozenset(
    [
        "cat",
        "head",
        "tail",
        "ls",
        "wc",
        "grep",
        "stat",
        "du",
        "df",
        "pwd",
        "date",
        "ps",
        "which",
        "file",
        "uniq",
        "cut",
        "echo",
    ]
)
_LOOK_ONLY_PAIRS = frozenset(
    {
        ("git", "status"),
        ("git", "log"),
        ("git", "diff"),
        ("git", "show"),
        ("tailscale", "status"),
    }
)

_idle = threading.Event()
_pending: dict[str, Any] | None = None
_lock = threading.Lock()
_runs: dict[str, int] = {}
_denied: set[str] = set()
_reads_allowed = False


def look_only(cmd: str) -> bool:
    """True only for a single command that cannot change anything."""
    if any(c in cmd.replace("2>&1", "") for c in ";&|<>`$\n"):
        return False
    try:
        words = shlex.split(cmd)
    except ValueError:
        return False
    if not words or any(w.startswith("--output") for w in words):
        return False
    return words[0] in _LOOK_ONLY or tuple(words[:2]) in _LOOK_ONLY_PAIRS


def _show(text: str, state: str) -> None:
    """Put a line on Tahuti's run card, opening the card if it has closed."""
    try:
        _write_json(CAPTION, {"text": text, "state": state, "time": time.time()})
        try:
            os.kill(int(PULSE_PID.read_text().strip()), 0)
            return
        except (OSError, ValueError):
            pass
        card = subprocess.Popen(
            ["/usr/bin/python3", str(CARD), "--pulse", "60"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")},
            start_new_session=True,
        )
        PULSE_PID.write_text(str(card.pid))
    except OSError as exc:
        print(f"  card update failed: {exc}")


def progress(step: int, reply: str) -> None:
    action = next(
        (ln.strip() for ln in reply.splitlines() if ln.strip().startswith("RUN")),
        "thinking",
    )
    _show(f"Step {step} · {action[:70]}", "working")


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
        if time.time() - pending.get("started", time.time()) > LONG_JOB_S:
            _show(f"Job finished. {reply[:200]}", "done")
    _idle.set()


def busy() -> None:
    """A new request is starting."""
    global _reads_allowed
    _reads_allowed = False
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
    global _pending, _reads_allowed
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
    _reads_allowed = False
    with _lock:
        _pending = {
            "name": path.name,
            "seen": {id(m) for m in history},
            "started": time.time(),
        }
    _idle.clear()
    print(f"\n  🎙  {text}")
    put(text)
    return True


def card_text(what: str, is_command: bool = False) -> str:
    """The words on the approval card: what is being asked, in plain terms, then
    the exact thing, set apart so nothing is hidden in a wall of text."""
    first, _, rest = what.partition("\n")
    low = what.lower()
    if first.startswith("CREATE "):
        head, body = "Create a file", f"{first[7:]}\n{rest}".strip("\n")
        note = "Nothing is written until you approve."
    elif first.startswith("EDIT "):
        head, body = (
            "Change a file",
            what.split(" of ", 1)[-1] if " of " in first else what,
        )
        note = "Only the lines marked + and - change."
    elif "private" in low and not is_command:
        head, body = "Send private content to the cloud", what
        note = "This leaves your computer. Deny keeps it local."
    elif is_command:
        head, body = "Run a command", "$ " + what.strip()
        note = (
            "Read-only: nothing will change."
            if look_only(what)
            else "This can change things on your computer."
        )
    else:
        head, body, note = "Needs your okay", what, ""
    lines = [f"▍ {head}", "", *("  " + l for l in body.splitlines())]
    if note:
        lines += ["", f"  {note}"]
    return "\n".join(lines)


def approval_card(
    what: str, answer: Callable[[bool], None], is_command: bool = False
) -> Callable[[], None]:
    """Put a waiting question on screen as a card. Nobody watches this pane.

    `answer` is called only for a real tap: True for "Approve once", False for
    "Deny". A card that fails or is closed answers nothing, so the question
    stays open in the pane. Returns a function that takes the card down.
    """
    readable = is_command and look_only(what)
    if readable and _reads_allowed:
        # Answer after the prompt starts waiting: it clears its queue first.
        timer = threading.Timer(0.4, answer, [True])
        timer.start()
        return timer.cancel
    flags = ["--ask", "--once"] + (["--reads"] if readable else [])
    card = None
    try:
        card = subprocess.Popen(
            ["/usr/bin/python3", str(CARD), *flags],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")},
        )
        assert card.stdin is not None and card.stdout is not None  # both PIPE
        card.stdin.write(card_text(what, is_command))
        card.stdin.close()
        output = card.stdout
    except OSError as exc:
        print(f"  approval card unavailable: {exc}")
        if card is not None and card.poll() is None:
            card.terminate()
        return lambda: None
    except Exception:
        if card is not None and card.poll() is None:
            card.terminate()
        raise
    closed = threading.Event()

    def _wait() -> None:
        verdict = output.read().strip()
        card.wait()
        global _reads_allowed
        if verdict == "reads" and readable and card.returncode == 0:
            _reads_allowed = True
            verdict = "once"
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
