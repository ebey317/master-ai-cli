"""A brand-new user with no key and no local chat model gets one plain sentence."""

import master_ai


def test_no_key_and_no_local_chat_model_answers_plainly(monkeypatch):
    import setup_wizard

    monkeypatch.setattr(master_ai, "KEYS", {"openrouter": "", "groq": None})
    monkeypatch.setattr(setup_wizard, "_ollama_models", lambda: [])
    assert master_ai._no_ai_connected() is True
    reply = master_ai.handle("hi", [])
    assert "No AI is connected yet" in reply
    assert "master-ai --setup" in reply


def test_any_cloud_key_means_an_ai_is_connected(monkeypatch):
    monkeypatch.setattr(master_ai, "KEYS", {"groq": "placeholder-not-a-real-key"})
    assert master_ai._no_ai_connected() is False


def test_local_chat_model_alone_counts_as_connected(monkeypatch):
    import setup_wizard

    monkeypatch.setattr(master_ai, "KEYS", {})
    monkeypatch.setattr(setup_wizard, "_ollama_models", lambda: ["qwen2.5:7b"])
    assert master_ai._no_ai_connected() is False


def test_plan_mode_with_no_ai_says_it_once_and_does_not_start_a_debate(
    monkeypatch, capsys
):
    import setup_wizard

    monkeypatch.setattr(master_ai, "KEYS", {})
    monkeypatch.setattr(setup_wizard, "_ollama_models", lambda: [])
    history = []
    out = master_ai._handle_plan(history, "write a note to my landlord")
    printed = capsys.readouterr().out
    assert out is None
    assert "No AI is connected yet" in printed
    assert "debating" not in printed
    assert history == []
