"""Tests for the mail-content GATHER source and the composer wiring.

2026-12-24: the two older mail sources only count; this source reads recent
Gmail messages and turns matching ones into candidates with evidence. These
tests use a fake IMAP connection and real email.message.EmailMessage bytes --
no network, no real inbox.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

import suggestive_thinking_sources as sts
from suggestive_thinking import Candidate


def _make_message(
    subject: str = "hello",
    body: str = "body text",
    sender: str = "friend@example.com",
    date: datetime | None = None,
) -> bytes:
    """Build a real RFC-822 message as bytes for the fake IMAP server."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = "elijah@example.com"
    if date is None:
        date = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)
    msg["Date"] = format_datetime(date)
    msg.set_content(body)
    return msg.as_bytes()


class _FakeIMAP:
    """Minimal fake matching the imaplib calls gather_mail_content makes."""

    def __init__(self, messages: dict[str, bytes]) -> None:
        self._messages = messages
        self.logged_out = False
        self._next_uid = 100

    def select(self, mailbox: str, readonly: bool = False) -> tuple[str, None]:
        assert mailbox == "INBOX"
        return "OK", None

    def uid(self, command: str, *args: object) -> tuple[str, list | None]:
        if command == "SEARCH":
            uids = [u.encode() for u in self._messages]
            return "OK", [b" ".join(uids)]
        if command == "FETCH":
            # imaplib hands the UID back as bytes; str(b"100") is "b'100'".
            raw_uid = args[0]
            uid = raw_uid.decode() if isinstance(raw_uid, bytes) else str(raw_uid)
            payload = self._messages.get(uid)
            if payload is None:
                return "NO", None
            tag = f"1 (UID {uid} RFC822 {{{len(payload)}}})"
            return "OK", [(tag.encode(), payload)]
        raise RuntimeError(f"unexpected IMAP command: {command}")

    def logout(self) -> None:
        self.logged_out = True


def _fake_connect(messages: list[bytes]):
    """Return a connect() callable that hands gather_mail_content a FakeIMAP."""
    uids = {str(100 + i): m for i, m in enumerate(messages)}

    def connect():
        return _FakeIMAP(uids), "elijah@example.com", "token"

    return connect


def test_grant_email_becomes_money_candidate_with_excerpt():
    msg = _make_message(
        subject="Grant opportunity: Community Growth Grant",
        body=(
            "Apply now for a $500 community growth grant. "
            "No background or degree requirement."
        ),
        sender="grants@foundation.org",
    )
    candidates = sts.gather_mail_content(connect=_fake_connect([msg]))
    assert len(candidates) == 1
    c = candidates[0]
    assert c.source.startswith("mail-content:money:")
    assert "grants@foundation.org" in c.headline
    assert "Grant opportunity" in c.headline
    assert "$500" in c.detail
    assert "No background or degree requirement" in c.detail
    assert sts._match_mail_lane((c.headline + " " + c.detail).lower()) == "money"
    assert c.novelty == 0.7
    assert c.actionable == 0.8
    assert c.timely == 0.8
    assert c.interruption_worthy == 0.65
    assert c.outcome == 0.8
    assert c.time_critical is False


def test_plain_chit_chat_yields_nothing():
    msg = _make_message(
        subject="Weekend plans?",
        body="Want to grab coffee on Saturday?",
        sender="friend@example.com",
    )
    assert sts.gather_mail_content(connect=_fake_connect([msg])) == []


def test_cap_per_run_limits_matching_emails():
    messages = [
        _make_message(subject=f"Grant {i}", body=f"Apply for grant {i}.")
        for i in range(5)
    ]
    candidates = sts.gather_mail_content(connect=_fake_connect(messages))
    assert len(candidates) == sts.MAIL_CONTENT_CAP_PER_RUN
    # newest three are UIDs 104, 103, 102
    assert [c.source for c in candidates] == [
        "mail-content:money:104",
        "mail-content:money:103",
        "mail-content:money:102",
    ]
    assert all("grant" in c.detail.lower() for c in candidates)


def test_connection_error_returns_empty_list():
    def boom():
        raise RuntimeError("IMAP down")

    assert sts.gather_mail_content(connect=boom) == []


def test_financial_aid_verification_is_time_critical():
    msg = _make_message(
        subject="Financial aid verification needed",
        body="Please verify your FAFSA information by January 1.",
        sender="financialaid@school.edu",
    )
    candidates = sts.gather_mail_content(connect=_fake_connect([msg]))
    assert len(candidates) == 1
    assert candidates[0].time_critical is True


def test_gather_all_includes_mail_candidates(monkeypatch):
    mail_candidate = Candidate(
        source="mail-content:money:999",
        headline='Mail from "funder": "Grant"',
        detail="grant detail",
        novelty=0.7,
        actionable=0.8,
        timely=0.8,
        interruption_worthy=0.65,
        outcome=0.8,
    )
    monkeypatch.setattr(sts, "gather_mail_content", lambda: [mail_candidate])
    monkeypatch.setattr(sts, "gather_upstream_proposals", lambda: [])
    monkeypatch.setattr(sts, "gather_stale_projects", lambda: [])
    monkeypatch.setattr(sts, "gather_gmail_unread", lambda: [])
    monkeypatch.setattr(sts, "gather_email_bridge_unread", lambda: [])
    monkeypatch.setattr(sts, "gather_sensei_chats", lambda: [])
    monkeypatch.setattr(sts, "gather_grant_deadlines", lambda: [])
    monkeypatch.setattr(sts, "gather_money_org", lambda: [])

    results = sts.gather_all()
    assert len(results) == 1
    assert results[0].source == "mail-content:money:999"


def test_composer_wiring_returns_composed_text_and_caps(monkeypatch):
    called = []

    def fake_ask(system: str, user: str, max_tokens: int = 400) -> str:
        called.append((system, user))
        return '{"text": "Free money grant", "why": ["grant detail"], "step": "apply"}'

    # Pre-load module so monkeypatch reaches it.
    import initiative_prompts

    monkeypatch.setattr(initiative_prompts, "default_ask", fake_ask)

    candidate = Candidate(
        source="mail-content:1",
        headline="Mail from funder: grant",
        detail="grant detail",
        novelty=0.7,
        actionable=0.8,
        timely=0.8,
        interruption_worthy=0.65,
        outcome=0.8,
    )

    sts._compose_count = 0
    text = sts._compose_for_delivery(candidate)
    assert text == "Free money grant -> apply"
    assert sts._compose_count == 1


def test_composer_wiring_falls_back_when_answer_fails_validation(monkeypatch):
    called = []

    def fake_ask(system: str, user: str, max_tokens: int = 400) -> str:
        called.append((system, user))
        # invented amount -> validate refuses
        return '{"text": "pays $5,000"}'

    import initiative_prompts

    monkeypatch.setattr(initiative_prompts, "default_ask", fake_ask)

    candidate = Candidate(
        source="mail-content:1",
        headline="Mail from funder: grant",
        detail="grant detail",
        novelty=0.7,
        actionable=0.8,
        timely=0.8,
        interruption_worthy=0.65,
        outcome=0.8,
    )

    sts._compose_count = 0
    assert sts._compose_for_delivery(candidate) is None


def test_composer_wiring_stops_at_cap(monkeypatch):
    def fake_ask(system: str, user: str, max_tokens: int = 400) -> str:
        return '{"text": "ok", "why": ["detail"], "step": ""}'

    import initiative_prompts

    monkeypatch.setattr(initiative_prompts, "default_ask", fake_ask)

    candidate = Candidate(
        source="mail-content:1",
        headline="h",
        detail="d",
        novelty=0.7,
        actionable=0.8,
        timely=0.8,
        interruption_worthy=0.65,
        outcome=0.8,
    )

    sts._compose_count = sts.COMPOSE_CAP_PER_RUN
    assert sts._compose_for_delivery(candidate) is None


class HermesPythonMovesTests(unittest.TestCase):
    """2026-12-25: Hermes rebuilt its environments under new folder names and the
    stored Python path went missing ("No such file or directory")."""

    def _env(self, root, name, google=True):
        py = Path(root) / "abc" / "environments" / name / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("")
        if google:
            (
                py.parent.parent
                / "lib"
                / "python3.11"
                / "site-packages"
                / "googleapiclient"
            ).mkdir(parents=True)
        return py

    def test_a_missing_path_finds_the_hermes_python_that_has_google(self):
        with tempfile.TemporaryDirectory() as d:
            self._env(d, "plain", google=False)
            good = self._env(d, "fresh")
            gone = Path(d) / "abc" / "environments" / "old" / "venv" / "bin" / "python"
            self.assertEqual(sts.current_hermes_python(gone, installs=Path(d)), good)

    def test_a_path_that_still_exists_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            kept = self._env(d, "here", google=False)
            self._env(d, "other")
            self.assertEqual(sts.current_hermes_python(kept, installs=Path(d)), kept)

    def test_none_when_no_hermes_python_has_google(self):
        with tempfile.TemporaryDirectory() as d:
            self._env(d, "plain", google=False)
            self.assertIsNone(
                sts.current_hermes_python(Path(d) / "gone", installs=Path(d))
            )

    def test_the_money_check_runs_with_the_current_python(self):
        with tempfile.TemporaryDirectory() as d:
            good = self._env(d, "fresh")
            stale = "/home/x/.hermes/installs/abc/environments/old/venv/bin/python"
            seen = {}

            def fake_run(cmd, **kw):
                seen["cmd"] = cmd
                return subprocess.CompletedProcess(cmd, 0, "found 0", "")

            with (
                mock.patch.object(sts, "HERMES_INSTALLS", Path(d)),
                mock.patch.object(sts.subprocess, "run", fake_run),
            ):
                out = sts._run_money_org_check(
                    {"payload": {"check_cmd": [stale, "google_api.py", "gmail"]}}
                )
            self.assertEqual(seen["cmd"], [str(good), "google_api.py", "gmail"])
            self.assertTrue(out.startswith("exit 0"))
