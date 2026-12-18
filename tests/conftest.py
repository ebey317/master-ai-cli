"""
Pytest fixtures for approval gate isolation.

Ensures each test gets a clean approval state and no leaked callbacks.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.approval_gate import clear_all_grants, set_explicit_callback


@pytest.fixture(autouse=True)
def _isolate_approval_state() -> None:
    """Reset approval stores and explicit callback after every test."""
    yield
    clear_all_grants()
    set_explicit_callback(None)


@pytest.fixture(autouse=True)
def _reset_stt_provider_skips(monkeypatch):
    """Each test starts with no provider in the 60-second skip window."""
    import stt_chain

    monkeypatch.setattr(stt_chain, "_skipped_until", {})
