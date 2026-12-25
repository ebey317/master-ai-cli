"""Suggestive thinking in a test never writes Lijah's real files or texts his phone.

Until 2026-12-24 the run_loop tests appended to the real suggestive-thinking
log (411 test rows since October), and the delivery tests recorded nudges in
the real notify state and handed them to the real Telegram sender: "quiet
nudge" and "loud nudge" got message numbers in October, and on 12-24 they
failed only because the bot token was missing. The root conftest now points
both files at throwaway copies and swaps the sender for one that never sends.
"""

from pathlib import Path

import suggestive_notify as sn
import suggestive_thinking as st
import suggestive_thinking_sources as src
import telegram_client

REAL_FILES = [
    Path.home() / "master-ai-cli" / "memory" / "suggestive-thinking-log.jsonl",
    Path.home() / "master-ai-cli" / "memory" / "suggestive-notify-state.json",
]


def _stamp(path):
    if not path.exists():
        return None
    info = path.stat()
    return (info.st_size, info.st_mtime_ns)


def _no_popup_or_voice(monkeypatch, tmp_path):
    monkeypatch.setattr(src, "NOTIFY_DESKTOP", tmp_path / "no-desktop-notify.sh")
    monkeypatch.setattr(src, "VOCALIZE_FLAG", tmp_path / "no-voice-flag")


def test_a_loop_run_and_a_delivery_leave_the_real_files_alone(monkeypatch, tmp_path):
    _no_popup_or_voice(monkeypatch, tmp_path)
    monkeypatch.setattr(st, "passes_relevance_filter", lambda c: (True, "stub"))
    before = [_stamp(p) for p in REAL_FILES]
    st.run_loop(
        gather=lambda: [st.Candidate(source="test", headline="surface-me")],
        deliver=src.deliver_default,
    )
    assert [_stamp(p) for p in REAL_FILES] == before


def test_a_delivery_in_a_test_never_reaches_telegram(monkeypatch, tmp_path):
    _no_popup_or_voice(monkeypatch, tmp_path)
    reached = []
    monkeypatch.setattr(
        telegram_client,
        "send_message",
        lambda *a, **k: reached.append(a) or {"ok": True, "message_id": 1},
    )
    src.deliver_default(st.Candidate(source="s", headline="quiet nudge"))
    assert reached == []
    # The nudge is still recorded, in this test's own copy of the state.
    (record,) = sn._load_state()["items"].values()
    assert record["question"] == "quiet nudge"
    assert record["status"] == "send_failed"


def test_a_held_pass_never_reaches_the_real_away_notice(tmp_path):
    import idle_reflect as ir
    import master_ai

    real = master_ai._pfile("away_notice.json")  # the profile's own file
    before = real.stat().st_mtime_ns if real.exists() else None
    ir.hold_away(master_ai._away_file(), ir.PassResult(skills=["x"]))
    assert master_ai._away_file().is_relative_to(tmp_path)
    assert (real.stat().st_mtime_ns if real.exists() else None) == before
