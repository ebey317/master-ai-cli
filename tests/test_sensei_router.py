"""The router's Groq lane must ask for a model Groq still serves.

Wrong behaviour caught: the lane hardcoded "llama-3.3-70b-versatile", which Groq
retired, so every call returned HTTP 404 (80 times in two days, 2026-12-19/20)
and the cloud chain fell through to nothing.
Oracle: the ids returned by GET api.groq.com/openai/v1/models on 2026-12-20 --
an external contract, not derived from the code under test.
"""

import io
import json

import sensei_router

GROQ_SERVES_2026_12_20 = {
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-safeguard-20b",
    "qwen/qwen3.8-27b",
}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_groq_lane_requests_a_model_groq_serves(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["body"] = json.loads(req.data)
        return _Resp(json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode())

    monkeypatch.setattr(sensei_router, "_keys", lambda: {"groq": "k"})
    monkeypatch.setattr(sensei_router.urllib.request, "urlopen", fake_urlopen)
    assert sensei_router.ask_cloud_groq([{"role": "user", "content": "x"}]) == "hi"
    assert seen["body"]["model"] in GROQ_SERVES_2026_12_20
