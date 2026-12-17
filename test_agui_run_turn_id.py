"""Real-handler regression for AG-UI turn-id continuation.

Only ``api_handle`` is stubbed at the model boundary. The test invokes the
real stt_server.Handler.do_POST method with an in-memory HTTP request/response
harness, so it remains compatible with safe_pytest's network namespace.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys

import pytest

import stt_server


@pytest.fixture
def stt_http(monkeypatch):
    initial_turn_id = "sensei-turn-initial-123"
    continuation_turn_id = "sensei-turn-next-456"
    calls: list[dict] = []
    with stt_server._API_TURNS_LOCK:
        stt_server._API_TURNS.pop(initial_turn_id, None)
    approved_lock = getattr(stt_server, "_APPROVED_RUN_ACTIONS_LOCK", None)
    if approved_lock:
        with approved_lock:
            stt_server._APPROVED_RUN_ACTIONS.pop(
                (initial_turn_id, "action-approval-1"), None
            )

    def fake_api_handle(payload):
        calls.append(dict(payload))
        if payload.get("parent_turn_id"):
            return {
                "reply": "approval round continued",
                "route": "test-route",
                "model": "test-model",
                "latency_ms": 2,
                "actions": [],
                "blocked_actions": [],
                "turn_id": continuation_turn_id,
                "turn_root": initial_turn_id,
                "round_num": 2,
                "done": True,
                "terminal_reason": None,
            }
        stt_server._API_TURNS[initial_turn_id] = {
            "source": "pupil",
            "lane": "local",
            "done": False,
        }
        return {
            "reply": "approval required",
            "route": "test-route",
            "model": "test-model",
            "latency_ms": 1,
            "actions": [
                {
                    "id": "action-approval-1",
                    "kind": "RUN",
                    "target": "safe-test-command",
                    "status": "waiting_for_approval",
                    "requires_confirm": True,
                    "executed": False,
                }
            ],
            "blocked_actions": [],
            "turn_id": initial_turn_id,
            "turn_root": initial_turn_id,
            "round_num": 1,
            "done": False,
        }

    monkeypatch.setattr(stt_server, "api_handle", fake_api_handle)
    return calls, initial_turn_id, continuation_turn_id


class _HandlerHarness:
    """Small transport shim around the real Handler.do_POST implementation."""

    _origin_is_extension = stt_server.Handler._origin_is_extension
    _require_extension_auth = stt_server.Handler._require_extension_auth
    _cors = stt_server.Handler._cors
    _json = stt_server.Handler._json

    def __init__(self, path: str, body: dict):
        self.path = path
        self.client_address = ("127.0.0.1", 12345)
        encoded_body = json.dumps(body).encode()
        self.headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(encoded_body)),
        }
        self.rfile = io.BytesIO(encoded_body)
        self.wfile = io.BytesIO()
        self.status = None
        self.response_headers: dict[str, str] = {}
        self.close_connection = False

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.response_headers[name] = value

    def end_headers(self):
        pass


def _post_json(calls, path: str, body: dict):
    request = _HandlerHarness(path, body)
    stt_server.Handler.do_POST(request)  # type: ignore[arg-type]
    return request.status, request.wfile.getvalue().decode()


def _parse_sse(text: str):
    events = []
    event_name = None
    data_lines: list[str] = []
    for line in text.splitlines() + [""]:
        if not line:
            if event_name is not None or data_lines:
                events.append((event_name, json.loads("\n".join(data_lines))))
            event_name, data_lines = None, []
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    return events


def test_agui_run_turn_id_roundtrips_through_real_continue_handler(
    stt_http, monkeypatch
):
    calls, initial_turn_id, continuation_turn_id = stt_http
    executor_calls = []

    class FakeRunResult(str):
        ok = True
        exit_code = 0
        stdout = "approved-command-output"

    class FakeMasterAI:
        def confirm_run(self, command, *, _externally_approved=False):
            executor_calls.append((command, _externally_approved))
            return FakeRunResult("approved-command-output")

    monkeypatch.setattr(
        stt_server, "_get_api_master_ai_module", lambda _lane: FakeMasterAI()
    )
    status, sse_text = _post_json(
        calls,
        "/agui/run",
        {
            "prompt": "do the guarded action",
            "session_id": "agui-test-session",
            "source": "pupil",
        },
    )
    assert status == 200

    events = _parse_sse(sse_text)
    names = [name for name, _payload in events]
    assert names == [
        "RUN_STARTED",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_RESULT",
        "TEXT_MESSAGE_START",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    finished = dict(events[-1][1])
    assert finished == {
        "runId": finished["runId"],
        "turn_id": initial_turn_id,
        "route": "test-route",
        "model": "test-model",
        "latency_ms": 1,
    }
    action = events[2][1]["args"]
    assert action["status"] == "waiting_for_approval"
    assert calls[0]["prompt"] == "do the guarded action"

    approval_body = {
        "parent_turn_id": finished["turn_id"],
        "action_id": action["id"],
        "session_id": "agui-test-session",
        "verdict": "approved",
    }
    run_status, run_text = _post_json(calls, "/chat/execute-approved", approval_body)
    assert run_status == 200
    run_result = json.loads(run_text)
    assert run_result["result"] == "success", run_result
    assert run_result["final_state"] == {
        "status": "success",
        "executed": True,
        "observed_text": "approved-command-output",
        "exit_code": 0,
    }
    assert executor_calls == [("safe-test-command", True)]

    # A retry returns the cached result and cannot execute the action again.
    replay_status, replay_text = _post_json(
        calls, "/chat/execute-approved", approval_body
    )
    assert replay_status == 200
    assert json.loads(replay_text)["replayed"] is True
    assert len(executor_calls) == 1

    action_result = {
        "action_id": action["id"],
        "verdict": "approved",
        "result": run_result["result"],
        "final_state": run_result["final_state"],
        "action": action,
    }
    continue_status, response_text = _post_json(
        calls,
        "/chat/continue",
        {
            "parent_turn_id": finished["turn_id"],
            "action_results": [action_result],
            "prompt": "continue",
            "session_id": "agui-test-session",
            "source": "pupil",
        },
    )
    assert continue_status == 200
    continued = json.loads(response_text)
    assert continued["turn_id"] == continuation_turn_id
    assert continued["turn_root"] == initial_turn_id
    assert continued["round_num"] == 2
    assert continued["done"] is True
    assert calls[1]["parent_turn_id"] == initial_turn_id
    assert calls[1]["action_results"] == [action_result]
    assert (
        "approved-command-output"
        in calls[1]["action_results"][0]["final_state"]["observed_text"]
    )
    assert len(calls) == 2


def test_externally_approved_command_still_hides_synthetic_master_ai_keys(tmp_path):
    """The new approval bridge must retain the real RUN sandbox boundary."""
    keys_file = tmp_path / ".master_ai_keys"
    keys_file.write_text("SYNTHETIC_ONLY=do-not-print\n", encoding="utf-8")
    keys_file.chmod(0o600)
    repo_root = pathlib.Path(__file__).resolve().parent
    script = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import master_ai
master_ai.MODE = "review"
if not master_ai.run_command("true").ok:
    print(json.dumps({"sandbox_unavailable": True}))
    raise SystemExit(77)
result = master_ai.confirm_run(
    "wc -c < ~/.master_ai_keys 2>/dev/null || echo 0",
    _externally_approved=True,
)
print(json.dumps({
    "ok": bool(getattr(result, "ok", False)),
    "output": str(result or ""),
}))
"""
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(tmp_path),
            "SENSEI_TUI": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(repo_root)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    if proc.returncode == 77:
        pytest.skip("RUN sandbox unavailable in this test environment")
    assert proc.returncode == 0, proc.stderr
    assert "SYNTHETIC_ONLY" not in proc.stdout + proc.stderr
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["ok"] is True, proc.stdout
    assert result["output"].strip() == "0", proc.stdout
