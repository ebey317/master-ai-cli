"""Common AI web routes: run, approve/decline, and the guards around them.

Drives the real stt_server.Handler.do_POST and the real skill_runtime engine.
Only the skill folder is a stand-in: a two-step recipe whose first step parks
at an approval and whose second step is the "write" that must only ever run
after approval. Oracle: the panel contract in the web app's common_ai.js
(ok/session_id/current_step/done/aborted/interrupt_reason/artifact) and the
engine's own INTERRUPT sentinel.
"""

from __future__ import annotations

import io
import json

import pytest

import skill_runtime as sr
import stt_server

RECIPE = """
from skill_runtime import Step, END

def start(state, params):
    return {"next": "write", "interrupt": True,
            "interrupt_reason": "approve the write?",
            "state_update": {"_pending_step": "write", "seen_params": sorted(params)}}

def write(state, params):
    return {"next": END, "artifact": {"text": "wrote it"}}

STEPS = [Step("start", start, "park"), Step("write", write, "gated write")]
ENTRYPOINT = "start"

def CHECK_PRECONDITIONS():
    pass
"""


@pytest.fixture
def fake_skill(tmp_path, monkeypatch):
    skill = tmp_path / "common-use-ai"
    skill.mkdir()
    (skill / "recipe.py").write_text(RECIPE)
    (skill / "SKILL.md").write_text("test skill")
    monkeypatch.setattr(sr, "_skill_dir", lambda name: tmp_path / name)
    return skill


class _Harness:
    _origin_is_extension = stt_server.Handler._origin_is_extension
    _require_extension_auth = stt_server.Handler._require_extension_auth
    _cors = stt_server.Handler._cors
    _json = stt_server.Handler._json

    def __init__(self, path, body, origin=None):
        self.path = path
        self.client_address = ("127.0.0.1", 4242)
        raw = json.dumps(body).encode()
        self.headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw)),
        }
        if origin:
            self.headers["Origin"] = origin
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None
        self.close_connection = False

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        pass

    def end_headers(self):
        pass


def post(path, body, origin=None):
    h = _Harness(path, body, origin)
    stt_server.Handler.do_POST(h)  # type: ignore[arg-type]
    return h.status, json.loads(h.wfile.getvalue().decode() or "{}")


RUN = "/skills/common-use-ai/run"
DECIDE = "/skills/common-use-ai/decision"


def test_run_parks_at_the_approval_and_reports_the_panel_shape(fake_skill):
    status, body = post(RUN, {"mode": "log"})
    assert status == 200 and body["ok"] is True
    assert body["current_step"] == "__interrupt__"
    assert body["interrupt_reason"] == "approve the write?"
    assert body["done"] is False and body["aborted"] is False
    assert body["artifact"] is None  # the gated write has NOT run


def test_browser_cannot_choose_filesystem_paths(fake_skill):
    _status, body = post(RUN, {"mode": "log", "home": "/etc", "answers": "/etc/passwd"})
    state = sr.load_state("common-use-ai", body["session_id"])
    assert state.data["seen_params"] == ["mode"]


def test_approve_releases_the_write_then_finishes(fake_skill):
    sid = post(RUN, {"mode": "log"})[1]["session_id"]
    status, body = post(DECIDE, {"session_id": sid, "decision": "approve"})
    assert status == 200
    assert body["done"] is True and body["aborted"] is False
    assert body["artifact"] == "wrote it"


def test_decline_ends_the_session_and_the_write_never_runs(fake_skill):
    sid = post(RUN, {"mode": "log"})[1]["session_id"]
    status, body = post(DECIDE, {"session_id": sid, "decision": "decline"})
    assert status == 200
    assert body["aborted"] is True and body["done"] is False
    assert body["artifact"] is None
    # and a later "approve" cannot resurrect it
    status2, body2 = post(DECIDE, {"session_id": sid, "decision": "approve"})
    assert status2 == 409 and body2["ok"] is False


@pytest.mark.parametrize("sid", ["../../etc/passwd", "a/b", "", "x" * 200, "..", "a b"])
def test_session_id_cannot_escape_the_sessions_folder(fake_skill, sid):
    status, body = post(DECIDE, {"session_id": sid, "decision": "approve"})
    assert status == 400 and body["ok"] is False


def test_unknown_session_is_404_and_bad_decision_is_400(fake_skill):
    assert post(DECIDE, {"session_id": "nope-123", "decision": "approve"})[0] == 404
    sid = post(RUN, {"mode": "log"})[1]["session_id"]
    assert post(DECIDE, {"session_id": sid, "decision": "maybe"})[0] == 400


def test_decision_on_a_finished_session_is_409(fake_skill):
    sid = post(RUN, {"mode": "log"})[1]["session_id"]
    assert post(DECIDE, {"session_id": sid, "decision": "approve"})[0] == 200
    assert post(DECIDE, {"session_id": sid, "decision": "approve"})[0] == 409


def test_a_browser_origin_is_refused(fake_skill):
    status, body = post(RUN, {"mode": "log"}, origin="https://evil.example")
    assert status in (401, 403)
    assert body.get("ok") is not True
