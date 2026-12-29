import importlib.util
import os
import shutil
import sys
import urllib.request
from pathlib import Path

import pytest


def _chrome_available() -> bool:
    return any(
        shutil.which(b) for b in ("google-chrome", "chromium", "chromium-browser")
    )


def _ollama_available() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2).read()
        return True
    except Exception:
        return False


def _pupil_available() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=2).read()
        return True
    except Exception:
        return False


def _cloud_keys_available() -> bool:
    return bool(
        os.environ.get("GROQ_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or os.environ.get("ANTHROPIC_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("CEREBRAS_API_KEY")
    )


# Environmental test modules that should be skipped entirely when their runtime
# is missing. This keeps the clean-install pass rate honest without editing dozens
# of individual test files.
MODULE_SKIP_RULES = [
    (
        "test_pupil_api.py",
        _pupil_available,
        "Pupil HTTP server not reachable at 127.0.0.1:8080",
    ),
    (
        "test_browser_directives.py",
        _pupil_available,
        "browser bridge not reachable at 127.0.0.1:8080",
    ),
    (
        "test_chrome_headless_e2e.py",
        _chrome_available,
        "Chrome/Chromium binary not found",
    ),
    (
        "test_drive_inspect_handler.py",
        _chrome_available,
        "Chrome/Chromium binary not found",
    ),
    (
        "test_identity_self_reference.py",
        _ollama_available,
        "Ollama not reachable at 127.0.0.1:11434",
    ),
    (
        "test_orchestrate_prefix_in_envelope.py",
        _cloud_keys_available,
        "no cloud API keys configured",
    ),
    (
        "test_plan_block_emission.py",
        _ollama_available,
        "Ollama not reachable at 127.0.0.1:11434",
    ),
]


def pytest_collection_modifyitems(config, items):
    force_skip = os.environ.get("MCLI_SKIP_ENV_TESTS", "0") in (
        "1",
        "true",
        "True",
        "yes",
    )
    for item in items:
        module_name = item.module.__name__
        for rule_module, predicate, reason in MODULE_SKIP_RULES:
            target = rule_module[:-3]  # strip .py
            if module_name == target:
                if force_skip or not predicate():
                    item.add_marker(pytest.mark.skip(reason=reason))
                break


# Lijah's real files that no test may write: the approval queue, the
# `pending` page built from it, the audit logs, and suggestive thinking's
# log and its record of the nudges sent to his phone. Resolved once at
# import, before any test can patch HOME.
_REAL_FILES_TESTS_MUST_NOT_WRITE = {
    "JSONL_FILE": Path.home() / "scripts" / ".pending_actions.jsonl",
    "MD_FILE": Path.home() / "scripts" / "pending_actions.md",
    "AUDIT_LOG": Path.home() / ".master_ai_audit.log",
    "AUDIT_LOG_JSONL": Path.home() / ".master_ai_audit_typed.jsonl",
    "LOG": Path.home() / "master-ai-cli" / "memory" / "suggestive-thinking-log.jsonl",
    "STATE_PATH": Path.home()
    / "master-ai-cli"
    / "memory"
    / "suggestive-notify-state.json",
}

# Loaded up front so they are patched below, including when the code under
# test imports them inside a function (deliver_default does).
_MODULES_THAT_WRITE_THEM = (
    "approval_queue",
    "suggestive_thinking",
    "suggestive_notify",
)


def _tests_never_send(text, reply_markup=None):
    """Stands in for suggestive_notify's Telegram sender in every test."""
    return {"ok": False, "error": "tests never send to Telegram", "message_id": None}


def _swap_real_defaults(monkeypatch, mod, scratch_for):
    """A function default is fixed when its module loads, so patching the
    module's constant does not reach it (suggestive_notify's functions take
    state_path=STATE_PATH). Swap any default that is one of the real files."""

    def real(d):
        return isinstance(d, (str, Path)) and str(d) in scratch_for

    for fn in list(vars(mod).values()):
        if not callable(fn) or getattr(fn, "__module__", None) != mod.__name__:
            continue
        defaults = getattr(fn, "__defaults__", None)
        if defaults and any(real(d) for d in defaults):
            monkeypatch.setattr(
                fn,
                "__defaults__",
                tuple(scratch_for[str(d)] if real(d) else d for d in defaults),
            )
        kwdefaults = getattr(fn, "__kwdefaults__", None)
        if kwdefaults and any(real(d) for d in kwdefaults.values()):
            monkeypatch.setattr(
                fn,
                "__kwdefaults__",
                {
                    k: scratch_for[str(d)] if real(d) else d
                    for k, d in kwdefaults.items()
                },
            )


@pytest.fixture(autouse=True)
def _keep_tests_out_of_lijahs_real_files(monkeypatch, tmp_path):
    """No test may write the real approval queue, its page, the audit logs,
    suggestive thinking's files or Sensei's away notice, or send a nudge to
    Lijah's phone.

    Tests that pointed JSONL_FILE at a scratch file still rewrote the real
    pending_actions.md (render_md runs on every queue/approve/reject) and
    appended to ~/.master_ai_audit.log, which both approval_queue and
    sensei_tables (Sensei's own audit lines) write. By 2026-12-24 that was
    4,753 test lines in the audit log and 40 test entries in the queue.
    The same day: 411 test rows in the suggestive-thinking log since
    October, and the delivery tests recorded nudges in the real notify
    state and handed them to the real Telegram sender ("quiet nudge" and
    "loud nudge" got message numbers in October; on 12-24 they failed only
    because the bot token was missing). Every loaded module still pointing
    at one of these files gets a throwaway file for the test; a test that
    points one at its own file still wins, since that happens after this.
    """
    for name in _MODULES_THAT_WRITE_THEM:
        try:
            __import__(name)
        except Exception:  # noqa: BLE001 - a run without the module has nothing to guard
            pass
    scratch = tmp_path / "queue_and_audit"
    scratch.mkdir(exist_ok=True)
    scratch_for = {
        str(real): scratch / real.name
        for real in _REAL_FILES_TESTS_MUST_NOT_WRITE.values()
    }
    # Sensei's away notice (what the quiet passes found, held until Lijah is
    # back) sits in the profile folder of whichever profile the test process
    # started under, so it is swapped by name, not by path.
    sensei = sys.modules.get("master_ai")
    if sensei is not None and hasattr(sensei, "_AWAY_FILE"):
        monkeypatch.setattr(sensei, "_AWAY_FILE", scratch / "away_notice.json")
    for mod in list(sys.modules.values()):
        holds_one = False
        for name, real in _REAL_FILES_TESTS_MUST_NOT_WRITE.items():
            try:
                current = getattr(mod, name, None)
            except Exception:  # noqa: BLE001 - lazy or odd modules must not break a test
                continue
            if current is not None and str(current) == str(real):
                monkeypatch.setattr(mod, name, scratch_for[str(real)])
                holds_one = True
        if holds_one:
            _swap_real_defaults(monkeypatch, mod, scratch_for)
    notify = sys.modules.get("suggestive_notify")
    if notify is not None and hasattr(notify, "_default_send"):
        monkeypatch.setattr(notify, "_default_send", _tests_never_send)
    yield


# The real session log, resolved once at import (before any test patches HOME).
_REAL_MASTER_LOG = Path.home() / "scripts" / "master.log"


@pytest.fixture(autouse=True)
def _keep_tests_out_of_the_real_master_log(monkeypatch, tmp_path):
    """No test may append to ~/scripts/master.log, at any level of the repo.

    The same guard used to live only in tests/conftest.py, and a pytest
    conftest applies only to the subtree below its directory. pyproject sets
    testpaths = ["."], so the root-level test files (test_mcp_call.py,
    test_test_failures_are_results.py) ran with NO log isolation. Their
    process_reply / _run_mcp_call_spec calls with fake commands (stub/echo,
    the blocked "somepkg --help", the failing "python3 build.py") landed
    every MCP_CALL_OK, MCP_CALL_FAIL, CHAIN_BLOCKED_FEEDBACK and
    CHAIN_EXEC_FAIL_FEEDBACK line in the real session log.

    Each module binds its own LOG_FILE at import (master_ai, validation_gate,
    sensei_router, sensei_tables), so patching one leaves the rest writing to
    the real file. Import the known log owners so they are in sys.modules,
    then point every loaded module whose LOG_FILE is the real log at a
    throwaway file for the length of the test.
    """
    for name in ("sensei_tables", "validation_gate", "sensei_router", "master_ai"):
        try:
            __import__(name)
        except Exception:  # noqa: BLE001 - an absent module has nothing to guard
            pass
    scratch = tmp_path / "master.log"
    for mod in list(sys.modules.values()):
        try:
            current = getattr(mod, "LOG_FILE", None)
        except Exception:  # noqa: BLE001 - odd modules must not break a test
            continue
        if current is not None and str(current) == str(_REAL_MASTER_LOG):
            monkeypatch.setattr(mod, "LOG_FILE", scratch)
    yield


def pytest_configure(config):
    if os.environ.get("MCLI_SKIP_ENV_TESTS", "0") in ("1", "true", "True", "yes"):
        config.addinivalue_line(
            "markers", "env: environmental test skipped in clean-install mode"
        )


# ── Modules that cannot even be imported (2026-09-28) ───────────────────
#
# A collection error is fatal: pytest reports "Interrupted: N errors during
# collection" and runs NONE of the suite. Two modules were doing exactly
# that on every run, taking ~840 other tests down with them.
#
# tests/test_model_reasoning.py and tests/test_model_switch_reasoning.py
# exercise scripts/model_reasoning.py and scripts/model_switch.py, which
# import `from sensei import config` (and `agent`). There is no `sensei`
# package anywhere in this ecosystem -- not in the repo, not installed, not
# in ~/projects/sensei, which is a project directory rather than a Python
# package. These are orphaned ports whose dependency is absent.
#
# The fix is deliberately to ignore them rather than to stub `sensei`:
# a hand-written fake config/agent would turn these green while the feature
# still cannot run, which is the same "green tests, dead code" trap that
# the session_cwd import in master_ai.py hit in this same session. The
# tests re-enable themselves automatically the day a real `sensei` package
# becomes importable.
#
# The production modules are left untouched. Nothing but each other and
# these two test files imports them, so there is no behaviour to preserve.
_UNIMPORTABLE_MODULES = [
    (
        "tests/test_model_reasoning.py",
        "sensei",
        "scripts/model_reasoning.py imports `sensei.config`, which is not a "
        "package in this ecosystem",
    ),
    (
        "tests/test_model_switch_reasoning.py",
        "sensei",
        "scripts/model_switch.py imports `sensei.config` and `sensei.agent`, "
        "which are not a package in this ecosystem",
    ),
]


def _dependency_absent(module: str) -> bool:
    """True when `module` cannot be found on sys.path."""
    try:
        return importlib.util.find_spec(module) is None
    except (ImportError, ValueError):
        return True


collect_ignore = [
    path for path, dep, _reason in _UNIMPORTABLE_MODULES if _dependency_absent(dep)
]


def pytest_report_header(config):
    if collect_ignore:
        return [
            f"ignoring {len(collect_ignore)} test module(s) with absent "
            f"dependencies: {', '.join(collect_ignore)}"
        ]
    return []
