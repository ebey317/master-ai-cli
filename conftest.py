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


# Lijah's approval queue, the `pending` page built from it, and the audit
# logs. Resolved once at import, before any test can patch HOME.
_REAL_QUEUE_AND_AUDIT_FILES = {
    "JSONL_FILE": Path.home() / "scripts" / ".pending_actions.jsonl",
    "MD_FILE": Path.home() / "scripts" / "pending_actions.md",
    "AUDIT_LOG": Path.home() / ".master_ai_audit.log",
    "AUDIT_LOG_JSONL": Path.home() / ".master_ai_audit_typed.jsonl",
}


@pytest.fixture(autouse=True)
def _keep_tests_out_of_the_real_approval_queue(monkeypatch, tmp_path):
    """No test may write the real approval queue, its page or the audit logs.

    Tests that pointed JSONL_FILE at a scratch file still rewrote the real
    pending_actions.md (render_md runs on every queue/approve/reject) and
    appended to ~/.master_ai_audit.log, which both approval_queue and
    sensei_tables (Sensei's own audit lines) write. By 2026-12-24 that was
    4,753 test lines in the audit log and 40 test entries in the queue.
    Every loaded module still pointing at one of these files gets a
    throwaway file for the test; a test that points one at its own file
    still wins, since that happens after this runs.
    """
    try:
        import approval_queue  # noqa: F401 - loaded so it is patched below
    except Exception:  # noqa: BLE001 - a run without the module has nothing to guard
        pass
    scratch = tmp_path / "queue_and_audit"
    scratch.mkdir(exist_ok=True)
    for mod in list(sys.modules.values()):
        for name, real in _REAL_QUEUE_AND_AUDIT_FILES.items():
            try:
                current = getattr(mod, name, None)
            except Exception:  # noqa: BLE001 - lazy or odd modules must not break a test
                continue
            if current is not None and str(current) == str(real):
                monkeypatch.setattr(mod, name, scratch / real.name)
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
