"""Regressions from the 2026-12-14 Sensei polish pass (idle, compact, titles).

Live symptoms they pin down:
  - "compacted — 121,663 → 121,746 chars": compaction freed nothing.
  - CTX:171% and "95% of 0 ctx": the pinned OpenRouter model's window was
    "unknown" because the catalog cache had never been downloaded.
  - title "you-re-all-set-that-s-the-current-out": a sentence slugged as a label.
"""

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import context  # noqa: E402
import master_ai as m  # noqa: E402


def _msg(role, n, tag=""):
    return {"role": role, "content": tag + ("x" * n)}


def test_compaction_frees_space_when_recent_turns_are_tool_output(monkeypatch):
    monkeypatch.setattr(context, "_compact_older_messages", lambda older: "summary")
    page = "[BROWSER_READ_PAGE RESULT] "
    history = [{"role": "system", "content": "rules"}]
    history += [_msg("user", 200), _msg("assistant", 200)] * 4  # older, small
    history += [_msg("user", 30000, page), _msg("assistant", 300)] * 6  # recent, huge
    before = sum(len(x["content"]) for x in history)

    assert context._compact_history_in_place(history)
    after = sum(len(x["content"]) for x in history)

    assert after < before * 0.4  # was: ~no change
    # The newest two messages are never clipped.
    assert len(history[-2]["content"]) == 30000 + len(page)
    assert len(history[-1]["content"]) == 300
    # A clipped message keeps its head (what ran) and says it was trimmed.
    clipped = history[2]["content"]
    assert clipped.startswith(page) and "trimmed during compaction" in clipped


def test_small_messages_are_left_alone():
    msg = {"role": "user", "content": "short"}
    assert context._clip_bulky(msg) is msg


def test_old_catalog_still_gives_the_real_window(monkeypatch, tmp_path):
    cache = tmp_path / "catalog.json"
    cache.write_text(
        json.dumps(
            {
                "ts": time.time() - 30 * 86400,  # a month old
                "models": [
                    {
                        "id": "nvidia/nemotron-3-ultra-550b-a55b:free",
                        "context_length": 1000000,
                    }
                ],
            }
        )
    )
    started = []
    monkeypatch.setattr(m, "_OPENROUTER_MODELS_CACHE", cache)
    monkeypatch.setattr(m, "_CATALOG_REFRESH_STARTED", False)
    monkeypatch.setattr(
        m.threading, "Thread", lambda **kw: started.append(kw) or _NoStart()
    )
    monkeypatch.setattr(m, "PINNED_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")

    tokens, source = m._active_model_context_tokens()

    assert tokens == 1000000 and source.startswith("openrouter:")
    assert len(started) == 1  # one background refresh of the old copy
    m._active_model_context_tokens()
    assert len(started) == 1  # never a second one in the same process


def test_missing_catalog_starts_a_download_without_blocking(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(m, "_OPENROUTER_MODELS_CACHE", tmp_path / "absent.json")
    monkeypatch.setattr(m, "_CATALOG_REFRESH_STARTED", False)
    monkeypatch.setattr(
        m.threading, "Thread", lambda **kw: started.append(kw) or _NoStart()
    )
    monkeypatch.setattr(m, "PINNED_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")

    m._active_model_context_tokens()

    assert len(started) == 1 and started[0]["daemon"] is True


class _NoStart:
    def start(self):
        pass


def test_sentence_from_the_model_is_not_used_as_a_title(monkeypatch):
    saved = []
    monkeypatch.setattr(
        m,
        "_ask_cloud_for_label",
        lambda msgs: (
            "You're all set — that's the current output of the command you ran."
        ),
    )
    monkeypatch.setattr(m, "load_thread_label", lambda: "")
    monkeypatch.setattr(m, "save_thread_label", saved.append)
    history = [
        {"role": "user", "content": "check my poolside api key"},
        {"role": "assistant", "content": "ok"},
    ]

    m._auto_label_bg(history)

    assert saved and "all-set" not in saved[0]
    assert saved[0] == "check-poolside-api"


def test_a_real_short_label_is_kept(monkeypatch):
    saved = []
    monkeypatch.setattr(m, "_ask_cloud_for_label", lambda msgs: "poolside-api-key")
    monkeypatch.setattr(m, "load_thread_label", lambda: "")
    monkeypatch.setattr(m, "save_thread_label", saved.append)

    m._auto_label_bg([{"role": "user", "content": "x"}])

    assert saved == ["poolside-api-key"]
