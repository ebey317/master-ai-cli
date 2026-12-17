"""An embedding model must never be chosen as the local chat model
(2026-12-16: nomic-embed-text:v1.5 was the only pulled model, became the
chat model, and every local continuation came back empty)."""

import hardware_model as hm


def _pulled(monkeypatch, names, ram=16):
    monkeypatch.delenv("MASTER_AI_LOCAL_MODEL", raising=False)
    monkeypatch.setattr(hm, "pulled_models", lambda *a, **k: list(names))
    monkeypatch.setattr(hm, "system_ram_gb", lambda *a, **k: ram)


def test_only_embedder_pulled_is_not_picked(monkeypatch):
    _pulled(monkeypatch, ["nomic-embed-text:v1.5"])
    assert hm.pick_local_model() != "nomic-embed-text:v1.5"


def test_chat_model_wins_over_embedder(monkeypatch):
    _pulled(monkeypatch, ["nomic-embed-text:v1.5", "qwen2.5:7b"])
    assert hm.pick_local_model() == "qwen2.5:7b"


def test_rerankers_and_bge_are_not_chat(monkeypatch):
    for n in ("bge-m3:567m", "mxbai-embed-large:335m", "qllama/bge-reranker-v2-m3"):
        assert hm.is_non_chat_model(n)
    for n in ("qwen2.5vl:3b", "llama3.1:8b", "gemma3:4b", "llava:latest"):
        assert not hm.is_non_chat_model(n)


def test_operator_override_still_wins(monkeypatch):
    _pulled(monkeypatch, ["qwen2.5:7b"])
    monkeypatch.setenv("MASTER_AI_LOCAL_MODEL", "my-model:1b")
    assert hm.pick_local_model() == "my-model:1b"
