"""Headless task execution mode for master-ai-cli.

This module provides a non-interactive mode for master-ai-cli that can be
invoked from another AI system or script, similar to Claude Code CLI's
print mode (`claude -p`). It parses tool directives from the model and
executes them in a bounded loop.

Example:
    python3 master_ai.py --task "List the files in this repo" --headless
    python3 master_ai.py --task-file /tmp/task.md --headless --json

It intentionally does NOT import the interactive UI, banner, permission
wizard, or setup wizard.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

# Import this repo's modules, not stale copies in ~/scripts or a fake HOME
# scripts dir. Tests that combine test_headless with the core suite have hit
# stale `typed_actions`/`sensei_tables` copies; pin the repo copy first.
_REPO_DIR = os.path.dirname(os.path.abspath(__file__))
if _REPO_DIR not in sys.path:
    sys.path.insert(0, _REPO_DIR)

import importlib

import checkpoints
import subagent_registry
import typed_actions

if os.path.realpath(typed_actions.__file__) != os.path.realpath(
    os.path.join(_REPO_DIR, "typed_actions.py")
):
    importlib.reload(typed_actions)

HEADLESS_DEFAULT_MAX_TURNS = 10

HEADLESS_NO_ACTION_PROMPT = (
    "Your previous reply contained no tool directive. Continue with the next "
    "directive; if the task is complete, reply with COMPLETE and no directives."
)


HEADLESS_SYSTEM_PROMPT = (
    "You are Master AI running headless: complete the user's task by emitting "
    "tool directives, one per line, and nothing else. Available directives:\n"
    "  READ: <path>                          Read a file; its content is returned to you.\n"
    "  CREATE: <path>                        Create/replace a file. Put its body on the following lines:\n"
    "    <<<CONTENT\n"
    "    <file body>\n"
    "    CONTENT\n"
    "  EDIT: <path>                          Patch a file. Next two blocks are old→new text:\n"
    "    <<<OLD\n"
    "    <exact old text>\n"
    "    OLD\n"
    "    <<<NEW\n"
    "    <replacement text>\n"
    "    NEW\n"
    "  RUN: <shell command>                  Run a shell command (create files, inspect, git, python, etc.).\n"
    "  RUNTERM: <shell command>              Like RUN, but in a persistent terminal session.\n"
    "  SUBAGENT: <name> | <task>             Delegate to a specialized subagent.\n"
    "Rules: one directive per line, no prose, no markdown fences. "
    "Keep commands non-interactive and safe (never rm -rf, sudo, mkfs, dd). "
    "After each tool result, emit the next directive; when the task is complete, "
    "reply with a brief summary and no directives."
)


def _workdir_note() -> str:
    """Tell the model where it is. Without this it guessed the home folder:
    parity task 5 wrote parse_log.sh to ~ and task 3 searched the disk for a
    file sitting in the task folder (2026-12-19)."""
    cwd = os.getcwd()
    return (
        f"\nWorking directory: {cwd}\n"
        "Every RUN and RUNTERM command starts in this directory, and relative "
        "paths in READ, CREATE and EDIT resolve here. Read and write the task's "
        "files here unless the task names a different absolute path."
        + (
            " Writes outside this directory are blocked; everything else is "
            "read-only, except /tmp, which is private to this run and thrown "
            "away afterwards. Put backups, helper scripts and other scratch "
            "files in /tmp, never in the working directory: leave it holding "
            "only what the task asked for (files cannot be deleted here)."
            if _fence_on()
            else ""
        )
    )


# ── Write fence ────────────────────────────────────────────────────────
# 2026-12-19: a headless benchmark run that did not know its folder searched
# ~ and renamed a function inside a real project (~/projects/hermes-voice).
# Headless runs may now write only inside their working folder (plus any
# --allow-write folders). CREATE/EDIT are checked here; RUN/RUNTERM run in a
# bubblewrap sandbox where the rest of the disk is read-only. If the sandbox
# cannot start, commands are refused, never run unfenced.
# Opt out: --no-fence or MASTER_AI_WRITE_FENCE=0.


def _fence_on() -> bool:
    return os.environ.get("MASTER_AI_WRITE_FENCE", "1") != "0"


def _write_roots() -> list[Path]:
    roots = [Path.cwd().resolve()]
    for extra in os.environ.get("MASTER_AI_WRITE_ROOTS", "").split(os.pathsep):
        if extra.strip():
            roots.append(Path(extra).expanduser().resolve())
    return roots


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _write_blocked(target: str) -> str | None:
    """Reason a write to *target* is refused, or None when it is allowed."""
    if not _fence_on():
        return None
    if not target:
        return "Blocked write: no path given"
    # resolve() follows symlinks, so a link inside the folder that points
    # outside it is caught too.
    resolved = (Path.cwd() / Path(target).expanduser()).resolve()
    roots = _write_roots()
    if any(_inside(resolved, r) for r in roots):
        return None
    return (
        f"Blocked write outside the working folder: {target} -> {resolved}. "
        f"Allowed: {', '.join(str(r) for r in roots)}"
    )


def _command_timeout() -> float:
    """Seconds one RUN/RUNTERM command may take (MASTER_AI_CMD_TIMEOUT)."""
    try:
        return max(1.0, float(os.environ.get("MASTER_AI_CMD_TIMEOUT", "120")))
    except ValueError:
        return 120.0


def _run_limited(argv: list[str], limit: float) -> tuple[str, bool]:
    """Run argv with no stdin, stdout+stderr combined, killed after *limit*
    seconds. The command gets its own process group and the whole group is
    killed on timeout -- subprocess.run(timeout=) kills only bash, and a
    backgrounded child holding the pipe open would hang the read forever."""
    import signal

    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        out, _ = proc.communicate(timeout=limit)
        return out or "", False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            out, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out = ""
        return out or "", True


_SANDBOX_OK: bool | None = None


def _sandbox_prefix() -> list[str] | None:
    """bwrap argv that makes everything read-only except the write roots."""
    global _SANDBOX_OK
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return None
    cmd = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    cmd += ["--tmpfs", "/tmp"]  # private scratch space, thrown away after
    cache = Path.home() / ".cache"
    if cache.is_dir():
        cmd += ["--tmpfs", str(cache)]  # tools that insist on a writable cache
    for root in _write_roots():
        cmd += ["--bind", str(root), str(root)]
    cmd += ["--chdir", str(Path.cwd()), "--die-with-parent", "--"]
    if _SANDBOX_OK is None:
        try:
            probe = subprocess.run(cmd + ["true"], capture_output=True, timeout=10)
            _SANDBOX_OK = probe.returncode == 0
        except Exception:
            _SANDBOX_OK = False
    return cmd if _SANDBOX_OK else None


def _default_headless_model(master_ai: Any) -> str | None:
    """Model for a headless run when none was given.

    A fresh install has no pinned model, and the router's fallback is the
    small local model -- which on 2026-12-19 answered a buyer's first task
    with unrunnable directives while a working cloud key sat unused. A
    headless run is an agent loop that needs a tool-capable model, so with
    no --model and no pin, any saved cloud key means: start on the cloud
    chain (its own fallback loop and local floor still apply). No cloud key
    keeps the old local behaviour.
    """
    if getattr(master_ai, "PINNED_MODEL", None):
        return None  # the router already uses the pin
    if not getattr(master_ai, "KEYS", None):
        return None
    names: frozenset[str] = getattr(master_ai, "CLOUD_MODEL_NAMES", frozenset())
    try:
        order = master_ai._load_fallback_order()
    except Exception:
        order = []
    for name in order:
        if name in names:
            return name
    return None


_DIRECTIVE_LIKE = re.compile(r"^\s*(RUN|RUNTERM|READ|CREATE|EDIT)\b(?!:)\s*\S", re.M)


def _load_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _read_file(target: str) -> str:
    try:
        return f"Content of {target}:\n{_load_text(target)}"
    except Exception as e:
        return f"Error reading {target}: {e}"


def _create_file(target: str, content: str) -> str:
    try:
        p = Path(target)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Created {target}"
    except Exception as e:
        return f"Error creating {target}: {e}"


def _edit_file(target: str, old: str, new: str) -> str:
    try:
        p = Path(target)
        text = p.read_text(encoding="utf-8")
        if old not in text:
            return f"Edit skipped: old text not found in {target}"
        p.write_text(text.replace(old, new), encoding="utf-8")
        return f"Edited {target}"
    except Exception as e:
        return f"Error editing {target}: {e}"


def _run_shell(command: str, *, allow_destructive: bool = False) -> str:
    # Very basic safety gate; in a real deployment this should reuse
    # master_ai's confirm_run / approval_queue path.
    # NOTE: dangerous tokens match on word boundaries, not substrings --
    # a plain substring check false-positives on innocent paths
    # (e.g. "rm" inside "/tmp/norm_probe.txt").
    lowered = command.lower()
    if not allow_destructive:
        if ":(){" in lowered.replace(" ", ""):
            return f"Blocked command (dangerous): {command}"
        words = set(re.findall(r"[a-z0-9_]+", lowered))
        if words & {"rm", "sudo", "mkfs", "dd", "format"}:
            return f"Blocked command (dangerous): {command}"
    argv = ["bash", "-c", command]
    if _fence_on():
        prefix = _sandbox_prefix()
        if prefix is None:
            return (
                f"Blocked command: the write fence sandbox (bubblewrap) is not "
                f"available, so `{command}` was not run. Install bubblewrap, or "
                "rerun with --no-fence to allow writes anywhere."
            )
        argv = prefix + argv
    # A command that waits for input or never exits (a server, `python3
    # app.py` asking a question) used to hang the whole run until an outer
    # timeout killed it: two 600 s benchmark timeouts on 2026-12-19. Commands
    # get no stdin and a time limit; the model is told when one is hit.
    limit = _command_timeout()
    try:
        out, timed_out = _run_limited(argv, limit)
    except Exception as e:
        return f"Error running `{command}`: {e}"
    if timed_out:
        return (
            f"Output of `{command}`:\n{out}\n[timed out after {limit:g}s and "
            "was stopped. Commands cannot read input; run servers in the "
            "background or check them with a short command.]"
        )
    try:
        if _fence_on() and "Read-only file system" in out:
            # Without this the model blamed the disk and told the user to
            # remount it read-write (2026-12-19).
            out += (
                "\n[write fence] That path is outside the working folder, which "
                "is read-only for this run on purpose. The disk is fine; do not "
                "suggest remounting. Tell the user the file was not written "
                "because of the fence, and that --allow-write DIR permits it.\n"
            )
        return f"Output of `{command}`:\n{out}"
    except Exception as e:
        return f"Error running `{command}`: {e}"


def _normalize_action(action: Any) -> dict[str, Any]:
    """Normalize a parsed action to the legacy dict shape.

    typed_actions.parse_reply() returns TypedAction dataclass instances
    (fields kind/target/create_content/edit_old/edit_new, kind uppercased)
    while the legacy fallback parser returns plain dicts
    (type/target/content/old/new/command, type lowercased). Without
    normalization _execute_action crashes with AttributeError on action.get().
    Accepts both shapes.
    """
    if isinstance(action, dict):
        return action
    to_dict = getattr(action, "to_dict", None)
    if callable(to_dict):
        d = to_dict()
    else:
        d = dict(getattr(action, "__dict__", {}) or {})
    if not isinstance(d, dict):
        return {"type": "unknown"}
    kind = str(d.get("kind", d.get("type", ""))).upper()
    target = d.get("target", "")
    return {
        "type": kind.lower(),
        "target": target,
        "content": d.get("content")
        if d.get("content") is not None
        else d.get("create_content", ""),
        "old": d.get("old", d.get("edit_old", d.get("find", ""))),
        "new": d.get("new", d.get("edit_new", d.get("replace", ""))),
        "command": d.get("command", "")
        or (target if kind in ("RUN", "RUNTERM") else ""),
        "name": d.get("name", "") or (target if kind == "SUBAGENT" else ""),
        "task": d.get("task", ""),
    }


def _execute_action(
    action: Any,
    session_id: str | None = None,
    checkpoint_log: list | None = None,
) -> str:
    d = _normalize_action(action)
    kind = d.get("type")
    sid = session_id or checkpoints.session_id()
    if kind in ("create", "edit"):
        target = d.get("target", "")
        blocked = _write_blocked(target)
        if blocked:
            return blocked
        if os.environ.get("MASTER_AI_CHECKPOINTS", "1") != "0" and target:
            try:
                cp = checkpoints.checkpoint(
                    sid,
                    [target],
                    label=f"{kind} {target}",
                )
                if checkpoint_log is not None:
                    checkpoint_log.append(cp)
            except Exception as e:
                return f"Checkpoint failed: {e}; action not run."
    if kind == "read":
        return _read_file(d.get("target", ""))
    if kind == "create":
        return _create_file(d.get("target", ""), d.get("content", ""))
    if kind == "edit":
        return _edit_file(
            d.get("target", ""),
            d.get("old", ""),
            d.get("new", ""),
        )
    if kind in ("run", "runterm"):
        return _run_shell(d.get("command", ""))
    if kind == "subagent":
        name = d.get("name", "")
        task = d.get("task", "")
        try:
            result = subagent_registry.run(name, task)
            return f"Subagent `{name}` result: {json.dumps(result)}"
        except Exception as e:
            return f"Subagent `{name}` error: {e}"
    return f"Unknown action type: {kind}"


def _execute_actions(
    actions: list[Any],
    session_id: str | None,
    checkpoint_log: list | None,
) -> list[str]:
    """Run a batch, parallelizing only consecutive READ actions.

    Reads have no side effects and no approval gate; CREATE/EDIT/RUN stay
    sequential and in order, so a write never races a read or another write.
    """
    if os.environ.get("MASTER_AI_PARALLEL_READS", "1") == "0":
        return [_execute_action(a, session_id, checkpoint_log) for a in actions]

    results: list[str] = []
    i = 0
    while i < len(actions):
        if _normalize_action(actions[i]).get("type") != "read":
            results.append(_execute_action(actions[i], session_id, checkpoint_log))
            i += 1
            continue
        batch: list[int] = []
        while i < len(actions) and _normalize_action(actions[i]).get("type") == "read":
            batch.append(i)
            i += 1
        workers = max(1, min(4, len(batch)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                idx: pool.submit(
                    _execute_action, actions[idx], session_id, checkpoint_log
                )
                for idx in batch
            }
            # Preserve the model's action order for the next prompt.
            for idx in batch:
                results.append(futures[idx].result())
    return results


class HeadlessRunner:
    """Runs a task non-interactively with a bounded tool loop."""

    def __init__(
        self,
        task: str | None = None,
        task_file: str | None = None,
        max_turns: int = HEADLESS_DEFAULT_MAX_TURNS,
        json_output: bool = False,
        model: str | None = None,
        max_continuations: int = 1,
        session_id: str | None = None,
    ):
        self.task = task
        self.task_file = task_file
        self.max_turns = max(max_turns, 1)
        self.max_continuations = max(max_continuations, 0)
        self.json_output = json_output
        self.model = model
        self.session_id = session_id or checkpoints.session_id()
        self.checkpoints: list[Path] = []
        self.history: list[dict[str, str]] = []
        self.output: list[str] = []

    def _load_task(self) -> str:
        if self.task:
            return self.task
        if self.task_file:
            return _load_text(self.task_file)
        raise ValueError("No task provided")

    def _model_reply(self, history: list[dict[str, str]]) -> str:
        """Real model call via master_ai.ask_model_router.

        ask_model_router() is the same provider-agnostic router the TUI uses:
        it picks local Ollama or cloud models (OpenRouter, OpenCode, NVIDIA,
        etc.) based on the active/pinned model. This makes the headless runner
        behave like Sensei rather than always using the default local model.
        """
        import master_ai

        messages = [{"role": h["role"], "content": h["content"]} for h in history]
        model = self.model or _default_headless_model(master_ai)
        text, _elapsed = master_ai.ask_model_router(messages, model=model)
        return text or ""

    def _parse_actions(self, reply: str) -> list[dict[str, Any]]:
        # Some MiMo/tool-chat models emit native XML tool calls
        # (<tool_call><function=RUN><parameter=command>...) instead of the
        # bare RUN:/CREATE:/EDIT: directives. Translate those before the
        # directive parser, otherwise the loop ends with "no actions" and
        # the model's work is never executed.
        text = reply

        def _fix_create_body_parameter(value: str) -> str:
            """MiMo sometimes puts a CREATE body in a parameter whose name
            starts with <<<CONTENT. Translate that to the plain CREATE
            directive so the body is not dropped or treated as a path."""
            pattern = re.compile(r"<function=CREATE>(.*?)</function>", re.I | re.S)

            def convert(match: re.Match[str]) -> str:
                block = match.group(1)
                path_match = re.search(
                    r"<parameter\s*=\s*path\s*>(.*?)</parameter\s*>",
                    block,
                    re.I | re.S,
                )
                body_match = re.search(
                    r"<parameter\s*=\s*<<<CONTENT(.*?)CONTENT</parameter\s*>",
                    block,
                    re.I | re.S,
                )
                if not path_match or not body_match:
                    return match.group(0)
                path = path_match.group(1).strip()
                body = body_match.group(1).strip("\n")
                return f"CREATE: {path}\n<<<CONTENT\n{body}\nCONTENT"

            return pattern.sub(convert, value)

        if "<function=create>" in text.lower():
            try:
                text = _fix_create_body_parameter(text)
            except Exception:
                pass

        def _fix_unnamed_parameter(value: str) -> str:
            """Turn `<parameter=ls ...>cmd</parameter>` into a named parameter.

            MiMo sometimes emits a parameter tag with no name at all. The first
            '>' can then be a shell redirect (2>/dev/null), so scan to the
            actual </parameter> and only treat the leading token as a name when
            it is a known parameter name.
            """
            known = {
                "command",
                "cmd",
                "path",
                "content",
                "data",
                "old",
                "new",
                "old_code",
                "new_code",
                "old_text",
                "new_text",
                "file",
                "code",
                "body",
                "text",
                "description",
                "name",
            }
            out: list[str] = []
            pos = 0
            low = value.lower()
            while True:
                start = low.find("<parameter=", pos)
                if start == -1:
                    out.append(value[pos:])
                    break
                end = value.find("</parameter>", start)
                if end == -1:
                    out.append(value[pos:])
                    break
                inner = value[start + len("<parameter=") : end]
                gt = inner.find(">")
                name = inner[:gt].strip() if gt != -1 else inner.strip()
                if name.lower() in known:
                    out.append(value[pos:start])
                    out.append(value[start : end + len("</parameter>")])
                else:
                    out.append(value[pos:start])
                    out.append(f"<parameter=command>{inner}</parameter>")
                pos = end + len("</parameter>")
            return "".join(out)

        if "<parameter=" in text.lower():
            try:
                text = _fix_unnamed_parameter(text)
            except Exception:
                pass

        if "<tool_call>" in text.lower() or "<function=" in text.lower():
            try:
                import re as _re

                import dispatch

                text = dispatch._xml_tool_calls_to_directives(text)
                text = _re.sub(r"</?tool_call[^>]*>", "\n", text, flags=_re.IGNORECASE)
                text = _re.sub(r"</?function[^>]*>", "\n", text, flags=_re.IGNORECASE)
            except Exception:
                pass
        try:
            if any(
                marker in text for marker in ("<<<CONTENT", "<<<FIND", "<<<REPLACE")
            ):
                parse = typed_actions.parse_reply_with_bodies
            else:
                parse = typed_actions.parse_reply
            return parse(text)
        except Exception:
            return self._fallback_parse(text)

    @staticmethod
    def _fallback_parse(reply: str) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        for line in reply.splitlines():
            line = line.strip()
            if line.startswith("READ:"):
                actions.append({"type": "read", "target": line[5:].strip()})
            elif line.startswith("CREATE:"):
                actions.append({"type": "create", "target": line[7:].strip()})
            elif line.startswith("EDIT:"):
                actions.append({"type": "edit", "target": line[5:].strip()})
            elif line.startswith("RUN:"):
                actions.append({"type": "run", "command": line[4:].strip()})
            elif line.startswith("RUNTERM:"):
                actions.append({"type": "runterm", "command": line[8:].strip()})
            elif line.startswith("SUBAGENT:"):
                actions.append({"type": "subagent", "name": line[9:].strip()})
        return actions

    def run(self) -> str:
        task = self._load_task()
        # The model cannot emit parseable directives unless it is taught the
        # format: without this system prompt it emits markdown prose, zero
        # actions parse, and the loop silently no-ops.
        self.history.append(
            {"role": "system", "content": HEADLESS_SYSTEM_PROMPT + _workdir_note()}
        )
        self.history.append({"role": "user", "content": task})

        no_action_streak = 0
        actions_run = 0
        malformed = False
        for _ in range(self.max_turns):
            reply = self._model_reply(self.history)
            self.history.append({"role": "assistant", "content": reply})
            self.output.append(reply)

            actions = self._parse_actions(reply)
            if not actions:
                if _DIRECTIVE_LIKE.search(reply or ""):
                    malformed = True
                no_action_streak += 1
                if no_action_streak > self.max_continuations:
                    break
                self.history.append(
                    {"role": "user", "content": HEADLESS_NO_ACTION_PROMPT}
                )
                continue
            no_action_streak = 0
            actions_run += len(actions)

            for result in _execute_actions(actions, self.session_id, self.checkpoints):
                self.output.append(result)
                self.history.append({"role": "user", "content": result})

        final = "\n".join(self.output)
        # A reply full of tool commands the CLI could not parse, with nothing
        # ever run, is not a success -- the 2026-12-19 buyer run reported
        # "success" after writing RUNTERM "..." lines that never executed.
        failed = malformed and actions_run == 0
        if failed:
            final += (
                "\n[error] The model wrote tool commands in a form the CLI "
                "could not run, so nothing was done. Try a stronger model "
                "with --model."
            )
        self.exit_status = "error" if failed else "success"
        if self.json_output:
            return json.dumps(
                {
                    "status": self.exit_status,
                    "result": final,
                    "turns": len(self.history),
                },
                indent=2,
            )
        return final

    def rewind_last(self) -> tuple[bool, str]:
        """Restore the newest checkpoint (undo the newest file-changing action)."""
        if not self.checkpoints:
            return False, "no checkpoints"
        return checkpoints.rewind(self.session_id, self.checkpoints[-1].name)


def announce_headless_start(task: str) -> None:
    """Show a desktop popup that Sensei started a headless (no-window) run.

    The person at the computer must always know when an agent is working where
    they can't see it. Popup only (never a phone push), and never during tests.
    Set MASTER_AI_NO_HEADLESS_NOTICE=1 to turn it off.
    """
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get(
        "MASTER_AI_NO_HEADLESS_NOTICE"
    ):
        return
    notify = Path.home() / "scripts" / "sensei-notify.sh"
    if not notify.exists():
        return
    short = " ".join(task.split())[:140]
    try:
        subprocess.Popen(
            [
                str(notify),
                "Headless agent started",
                f"Sensei started in the background (no chat window): {short}",
                "normal",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="master-ai", description="Master AI CLI")
    parser.add_argument("--setup", action="store_true", help="Run setup wizard")
    parser.add_argument("--uninstall", action="store_true", help="Run uninstall wizard")
    parser.add_argument("--task", "-t", type=str, help="Task to run in headless mode")
    parser.add_argument("--task-file", type=str, help="File containing the task")
    parser.add_argument("--headless", action="store_true", help="Run in headless mode")
    parser.add_argument(
        "--model",
        "-m",
        type=str,
        default=None,
        help="Model override for this headless task (passed to ask_model_router)",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=HEADLESS_DEFAULT_MAX_TURNS,
        help="Maximum tool turns in headless mode",
    )
    parser.add_argument(
        "--json", action="store_true", help="Output JSON in headless mode"
    )
    parser.add_argument(
        "--allow-write",
        action="append",
        default=[],
        metavar="DIR",
        help="Also allow writes inside DIR (repeatable)",
    )
    parser.add_argument(
        "--no-fence",
        action="store_true",
        help="Let the agent write anywhere (turns off the write fence)",
    )
    args = parser.parse_args(argv)
    if args.no_fence:
        os.environ["MASTER_AI_WRITE_FENCE"] = "0"
    if args.allow_write:
        extra = os.pathsep.join(str(Path(d).expanduser()) for d in args.allow_write)
        prior = os.environ.get("MASTER_AI_WRITE_ROOTS", "")
        os.environ["MASTER_AI_WRITE_ROOTS"] = os.pathsep.join(
            x for x in (prior, extra) if x
        )

    if not args.headless:
        print("Headless mode not enabled. Use --headless with --task or --task-file.")
        return 0

    if not args.task and not args.task_file:
        print("Error: --task or --task-file is required in headless mode.")
        return 1

    runner = HeadlessRunner(
        task=args.task,
        task_file=args.task_file,
        max_turns=args.max_turns,
        json_output=args.json,
        model=args.model,
    )
    announce_headless_start(args.task or f"task file {args.task_file}")
    if args.json:
        # --json output is for scripts: stdout must be exactly one JSON
        # document. Lane notices ("answering with backup: ...") used to print
        # ahead of it and broke every parser (2026-12-19 buyer install test).
        # Everything printed during the run goes to stderr instead.
        real_stdout = sys.stdout
        sys.stdout = sys.stderr
        try:
            result = runner.run()
        finally:
            sys.stdout = real_stdout
        print(result)
    else:
        print(runner.run())
    return 1 if getattr(runner, "exit_status", "success") == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
