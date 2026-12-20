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


# The real session log. Resolved once at import, before any test can patch HOME.
_REAL_MASTER_LOG = Path.home() / "scripts" / "master.log"


@pytest.fixture(autouse=True)
def _keep_tests_out_of_the_real_master_log(monkeypatch, tmp_path):
    """No test may append to ~/scripts/master.log.

    Each module binds its own LOG_FILE at import (validation_gate, sensei_router,
    sensei_tables, master_ai, ...), so patching one leaves the rest writing to the
    real file. Before this, the fail-closed tests put 1,300+ fake VALIDATOR_CRASH
    and VALIDATION_GATE_UNAVAILABLE lines into the real log. Point every module
    whose LOG_FILE is the real log at a throwaway file for the length of the test.
    """
    scratch = tmp_path / "master.log"
    for mod in list(sys.modules.values()):
        try:
            current = getattr(mod, "LOG_FILE", None)
        except Exception:  # noqa: BLE001 - lazy or odd modules must not break collection
            continue
        if current is not None and str(current) == str(_REAL_MASTER_LOG):
            monkeypatch.setattr(mod, "LOG_FILE", scratch)
    yield


@pytest.fixture(autouse=True)
def _reset_stt_provider_skips(monkeypatch):
    """Each test starts with no provider in the 60-second skip window."""
    import stt_chain

    monkeypatch.setattr(stt_chain, "_skipped_until", {})
