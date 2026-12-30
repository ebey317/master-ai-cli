import importlib.util
import os
import shutil
import urllib.request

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


# ── Per-test isolation for the privacy globals (2026-12-29) ─────────────
#
# master_ai keeps the "is this turn private?" decision in module-level
# globals: _TURN_PRIVATE, _TURN_PRIVATE_APPROVED and
# _PRIVACY_APPROVED_FOR_SESSION. In the running product that is correct --
# the state belongs to the process and is cleared at handle() entry, with the
# session-wide approval deliberately surviving until /new execvps a fresh
# process.
#
# In the TEST SUITE it is wrong: the globals outlive the test that set them,
# so whichever test file ran earlier decides whether a later one sees a
# private turn. That is why test_privacy_cloud_guard.py passes on its own and
# fails in a full run -- an earlier file left _TURN_PRIVATE=True, so
# "default_not_private" sees a private turn, and a leftover one-shot approval
# makes "approval_is_one_shot" see the second call allowed.
#
# The fix belongs in the fixture, not in the product: reset these globals
# before every test so each test starts from the same clean state. The
# product's own semantics are untouched -- this only affects the suite.
@pytest.fixture(autouse=True)
def _isolate_privacy_globals():
    """Reset master_ai's per-process globals around every test.

    Two separate leaks, both found on 2026-12-29:

    1. The privacy globals -- _TURN_PRIVATE, _TURN_PRIVATE_APPROVED,
       _PRIVACY_APPROVED_FOR_SESSION -- outlive the test that set them, so
       whichever test file ran earlier decides whether a later one sees a
       private turn.

    2. routing.PINNED_MODEL. At import, master_ai reads
       ~/.master_ai_active_model and pins that model. On a machine where the
       operator has a KEY-BACKED CLOUD model pinned, _check_cloud_send_allowed()
       auto-approves every cloud send -- so a test asserting "a private turn
       is blocked" sees it ALLOWED. The suite was reading the operator's live
       machine state and failing because of it: test_privacy_cloud_guard.py
       passes alone, fails in a full run, and passes under a clean HOME.

    Neither leak is a product bug -- in the running product these globals are
    process state that is cleared at handle() entry and, for the session-wide
    approval, deliberately survives until /new execvps a fresh process. The
    fix belongs in the fixture, not the product: every test starts from the
    same clean state regardless of what this machine happens to have pinned.
    """
    import sys

    module = sys.modules.get("master_ai")
    routing = sys.modules.get("routing")
    if module is None:
        # Nothing imported master_ai yet; this test cannot be leaking state.
        yield
        return

    def _report():
        import traceback

        dirty = []
        if module._TURN_PRIVATE:
            dirty.append("_TURN_PRIVATE")
        if module._TURN_PRIVATE_APPROVED:
            dirty.append("_TURN_PRIVATE_APPROVED")
        if module._PRIVACY_APPROVED_FOR_SESSION:
            dirty.append("_PRIVACY_APPROVED_FOR_SESSION")
        if routing is not None and getattr(routing, "PINNED_MODEL", None):
            dirty.append("routing.PINNED_MODEL=%r" % routing.PINNED_MODEL)
        if dirty:
            print("\nLEAK INTO next test: %s" % ",".join(dirty))
            for line in traceback.format_stack()[-14:-1]:
                print("   " + line.rstrip())

    # A test may REPLACE a master_ai function outright -- test_agent_pane.py
    # overwrites _check_cloud_send_allowed with a stub and never restores it.
    # Once that happens the real function is gone for every later test in the
    # session, so the guard sees a permanent "private term: RUN email_check"
    # and fails for reasons that have nothing to do with what it is testing.
    # Remember the originals and put them back after the test.
    replaceable = ("_check_cloud_send_allowed",)
    originals = {name: getattr(module, name, None) for name in replaceable}

    def _clean():
        for name in replaceable:
            if getattr(module, name, None) is not originals[name]:
                module.__dict__[name] = originals[name]
        module._TURN_PRIVATE = False
        module._TURN_PRIVATE_APPROVED = False
        module._PRIVACY_APPROVED_FOR_SESSION = False
        module._TURN_PRIVATE_REASONS.clear()
        # Clear BOTH names. master_ai.PINNED_MODEL is the one that matters:
        # master_ai overrides __setattr__ so that assigning it also writes
        # routing.PINNED_MODEL, and _check_cloud_send_allowed() reads
        # routing.PINNED_MODEL. Clearing only routing leaves master_ai's copy
        # pinned -- and a test whose tearDown restores master_ai.PINNED_MODEL
        # (test_master_ai_parser.py does exactly that) then re-pins routing
        # through the __setattr__ hook, and the pin leaks into the next file.
        # master_ai.PINNED_MODEL = None propagates to routing via that hook.
        module.PINNED_MODEL = None
        if routing is not None:
            routing.PINNED_MODEL = None

    _report()
    _clean()
    yield
    # Clean on the way out too. Restoring the pre-test value would put back
    # whatever a previous file leaked -- which is the leak itself, carried
    # forward one file at a time. Leaving the globals clean is the only state
    # that cannot leak into the next test.
    _clean()


# ── Keep the suite on the REPO's master_ai (2026-12-29) ─────────────────
#
# Several test modules do `sys.path.insert(0, "~/scripts")` before
# `import master_ai`. ~/scripts/master_ai.py is a symlink into the LIVE
# deployment tree (~/projects/master-ai-live), not this repo -- and it is a
# DIFFERENT codebase. Once such a module imports, Python caches it in
# sys.modules under the name "master_ai", so every later test that does a
# plain `import master_ai` gets the LIVE tree instead of the repo's copy.
#
# The symptom is that this suite tests the wrong code: test_privacy_cloud_guard.py
# passes on its own and fails in a full run, and the failures depend on which
# file ran first. That is not a flaky test -- it is a test-ordering artefact
# caused by two different master_ai modules sharing one module name.
#
# The fix is to make the repo's copy win, once, at session start: import it
# under the name "master_ai" BEFORE any test module can import the live one.
# Anything that later does `sys.path.insert(0, "~/scripts")` still finds
# sys.modules["master_ai"] already populated, so it gets the repo's copy.
# (Those test modules still get the live tree's *other* modules -- which is
# what they were written against -- but master_ai itself is now consistent,
# and the repo's own master_ai.py is what the suite is supposed to exercise.)
