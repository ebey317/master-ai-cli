"""Live reply streaming: cloud replies appear in the TUI as they are written.

Oracle: the OpenAI chat-completions streaming format (Server-Sent Events,
`data: {"choices":[{"delta":{...}}]}` lines ending in `data: [DONE]`) and
the non-streamed response shape every lane already parses
(`result["choices"][0]["message"]`). Before 2026-12-19 every cloud reply was
fetched whole behind the [thinking] line, so nothing reached the screen until
the model had finished.
"""

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import master_ai
import sensei_tui

PIECES = ["Hello", " there", ", Lijah.", "\nRUN: ls -la", "\nAll done."]


class _Handler(BaseHTTPRequestHandler):
    mode = "ok"
    seen: list = []

    def log_message(self, *_a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(body)
        if not body.get("stream"):
            out = json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "".join(PIECES),
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"total_tokens": 7},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = [{"choices": [{"delta": {"content": p}}]} for p in PIECES]
        if type(self).mode == "tools":
            events = [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "c1",
                                        "function": {
                                            "name": "RUN",
                                            "arguments": '{"comm',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": 'and": "ls"}'},
                                    }
                                ]
                            }
                        }
                    ]
                },
            ]
        events[-1]["choices"][0]["finish_reason"] = "stop"
        events.append({"choices": [], "usage": {"total_tokens": 7}})
        for i, ev in enumerate(events):
            if type(self).mode == "broken" and i == 2:
                self.wfile.write(b'data: {"error": {"message": "upstream reset"}}\n\n')
                self.wfile.flush()
                return
            self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture()
def server():
    _Handler.mode = "ok"
    _Handler.seen = []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"
    srv.shutdown()


def _req(url):
    return urllib.request.Request(
        url,
        data=json.dumps(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )


class _Screen:
    def __init__(self):
        self.updates = []

    def stream_update(self, text):
        self.updates.append(text)


def test_without_a_tui_the_call_is_not_streamed(server, monkeypatch):
    monkeypatch.setattr(master_ai, "_SENSEI_APP", None)
    result = master_ai._chat_completion_json(_req(server), 5)
    assert _Handler.seen[-1].get("stream") is None
    assert result["choices"][0]["message"]["content"] == "".join(PIECES)


def test_with_a_tui_text_reaches_the_screen_as_it_is_written(server, monkeypatch):
    screen = _Screen()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", screen)
    monkeypatch.setattr(master_ai, "_STREAM_MIN_INTERVAL", 0.0)
    result = master_ai._chat_completion_json(_req(server), 5)

    assert _Handler.seen[-1]["stream"] is True
    texts = [u for u in screen.updates if u]
    assert texts[0] == "Hello"
    assert texts[-1] == "".join(PIECES)
    assert all(b.startswith(a) for a, b in zip(texts, texts[1:], strict=False))
    assert screen.updates[-1] is None  # finished
    # Same shape the lanes parse from a non-streamed reply.
    assert result["choices"][0]["message"]["content"] == "".join(PIECES)
    assert result["choices"][0]["finish_reason"] == "stop"
    assert result["usage"] == {"total_tokens": 7}
    assert master_ai._STREAM_OWNER is None


def test_tool_call_deltas_are_reassembled(server, monkeypatch):
    _Handler.mode = "tools"
    monkeypatch.setattr(master_ai, "_SENSEI_APP", _Screen())
    result = master_ai._chat_completion_json(_req(server), 5)
    call = result["choices"][0]["message"]["tool_calls"][0]
    assert call["id"] == "c1"
    assert call["function"]["name"] == "RUN"
    assert json.loads(call["function"]["arguments"]) == {"command": "ls"}


def test_a_stream_that_fails_half_way_clears_its_preview(server, monkeypatch):
    _Handler.mode = "broken"
    screen = _Screen()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", screen)
    monkeypatch.setattr(master_ai, "_STREAM_MIN_INTERVAL", 0.0)
    with pytest.raises(RuntimeError):
        master_ai._chat_completion_json(_req(server), 5)
    assert screen.updates[-2:] == ["", None]
    assert master_ai._STREAM_OWNER is None


def test_only_one_lane_draws_at_a_time(server, monkeypatch):
    screen = _Screen()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", screen)
    monkeypatch.setattr(master_ai, "_STREAM_OWNER", -1)  # another lane drawing
    result = master_ai._chat_completion_json(_req(server), 5)
    assert screen.updates == []
    assert _Handler.seen[-1].get("stream") is None
    assert result["choices"][0]["message"]["content"] == "".join(PIECES)


def test_preview_hides_directives_and_half_typed_lines():
    shown = sensei_tui.stream_preview_text(
        "Checking your repos.\nRUN: gh repo list\nREAD: notes.md\nAlmost there\nRU"
    )
    assert shown == "Checking your repos.\nAlmost there"
    assert (
        sensei_tui.stream_preview_text("Here you go.<tool_call><function=RUN>ls")
        == "Here you go."
    )
    assert (
        sensei_tui.stream_preview_text("Writing it.\nCREATE: a.py\n<<<CONTENT\nx=1")
        == "Writing it."
    )


def test_tui_shows_the_preview_then_swaps_it_for_the_real_reply():
    app = sensei_tui.SenseiApp()

    def shown():
        app._render_output_base()
        return app._output_render_text

    app.stream_update("Sixteen public repos")
    assert "Sixteen public repos" in shown()
    app.stream_update(None)  # finished, still shown until the reply prints
    assert "Sixteen public repos" in shown()
    app.write("You have 16 public repositories.\n")
    text = shown()
    assert "You have 16 public repositories." in text
    assert "Sixteen public repos" not in text
