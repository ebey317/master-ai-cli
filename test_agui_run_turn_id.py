"""Real-handler regression for AG-UI turn-id continuation.

Only ``api_handle`` is stubbed at the model boundary. The test invokes the
real stt_server.Handler.do_POST method with an in-memory HTTP request/response
harness, so it remains compatible with safe_pytest's network namespace.
"""

from __future__ import annotations

import io
import json

import pytest

import stt_server


@pytest.fixture
def stt_http(monkeypatch):
    initial_turn_id = "sensei-turn-initial-123"
    continuation_turn_id = "sensei-turn-next-456"
    calls: list[dict] = []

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
        encoded_body = json.dumps(body).encode()
        self.headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(encoded_body)),
        }
        self.rfile = io.BytesIO(encoded_body)
        self.wfile = io.BytesIO()
        self.status = None
        self.response_headers = {}
        self.close_connection = False

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.response_headers[name] = value

    def end_headers(self):
        pass


def _post_json(calls, path: str, body: dict):
    request = _HandlerHarness(path, body)
    stt_server.Handler.do_POST(request)
    return request.status, request.wfile.getvalue().decode()


def _parse_sse(text: str):
    events = []
    event_name = None
    data_lines = []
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


def test_agui_run_turn_id_roundtrips_through_real_continue_handler(stt_http):
    calls, initial_turn_id, continuation_turn_id = stt_http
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

    # Simulate the approval's result payload. This crosses the actual
    # /chat/continue Handler branch, which must pass the exact parent id to
    # api_handle and return that continuation's response.
    action_result = {
        "action_id": action["id"],
        "verdict": "approved",
        "result": {"approved": True},
        "final_state": "approved",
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
    assert len(calls) == 2
