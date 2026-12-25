"""
Validate that tests/ stays mapped to the source tree.

Reality-first convention of this repo:
- Most tests are loose files at tests/ root:  test_<module>.py must map to
  <module>.py at the repo root or scripts/.
- Tool tests (scripts/tools/*) live under tests/tools/.
- Genuinely unmatched loose files are listed in KNOWN_UNMAPPED (a cleanup
  backlog — shrink this set over time).
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
TESTS_ROOT = REPO_ROOT / "tests"

# Loose test files with no matching source module yet (cleanup backlog).
KNOWN_UNMAPPED = {
    "test_stt_server_write_guard.py",  # tests stt_server.py write authorization
    "test_upstream_integrator_cloud.py",  # tests scripts/upstream_integrator.py
    "test_headless.py",  # tests headless_runner.py via sys.path dance
    "test_oauth_callback_rfc9207.py",  # extends scripts/oauth_callback.py (RFC variant)
    "test_skill_blueprint.py",  # tests scripts/skill_metadata.py (multi-class)
    "test_model_switch_reasoning.py",  # tests scripts/model_reasoning.py + model_switch.py
    "test_tests_tree_layout.py",  # this file
    "test_verifiers_extra.py",  # supplementary cases for verifiers.py
    "test_master_ai_core.py",  # smoke/e2e driver for master_ai.py
    # ninja/ package tests: the mapper only looks at the repo root and scripts/
    "test_avatar_approval_wait.py",  # ninja/avatar_approval.py
    "test_avatar_lifetime.py",  # ninja/avatar_approval.py (lifetime rules, caption parsing)
    "test_no_auto_agent_loop.py",  # source guard on master_ai.py: no auto agent-loop routing
    "test_subagent_status_integration.py",  # cross-cutting live-board integration
    "test_overlay_anchor.py",  # ninja/state_machine.py
    "test_pack_for_sale.py",  # tests pack_for_sale.sh (shell script, no .py module)
    "test_key_setup_mimo.py",  # provider setup + redaction, source modules adjacent
    # 2026-12-19: registered so the layout gate is green again (it had been
    # failing since ~2026-12-18); each comment names the module(s) covered.
    "test_cloud_provider_prefixes.py",  # master_ai.py provider-prefix routing
    "test_followup_provider.py",  # stt_server.py follow-up provider
    "test_headless_fresh_install.py",  # headless_runner.py fresh-install defaults
    "test_headless_workdir.py",  # headless_runner.py working-directory prompt
    "test_headless_write_fence.py",  # headless_runner.py write fence + command limits
    "test_help_commands_exist.py",  # master_ai.py --help against installed commands
    "test_install_update.py",  # install.sh --update (shell script)
    "test_live_reply_stream.py",  # master_ai.py streaming + sensei_tui.py preview
    "test_no_ai_connected.py",  # master_ai.py no-AI-connected message
    "test_orchestration_job_application_prompt.py",  # orchestration job-application prompt
    "test_pack_excludes.py",  # pack_excludes.txt via rsync (pack_for_sale.sh)
    "test_plan_debate_fallback.py",  # master_ai.py + sensei_reasoning_loop.py
    "test_plan_gate_no_key.py",  # plan_jev_gate.py
    "test_plan_mode_questions.py",  # master_ai.py plan-mode question path
    "test_read_tag_wrap.py",  # master_ai.py READ tag wrapping
    "test_reasoning_auto.py",  # master_ai.py auto reasoning level
    "test_registry_user_agent.py",  # provider_registry.py
    "test_sensei_stops.py",  # reply_bodies.py + harness_faults.py + dispatch.py, end to end
    "test_run_prose_payload.py",  # master_ai.py + stt_server.py RUN prose
    "test_screen_look_intent.py",  # master_ai.py screen-look intent
    "test_sensei_tui_shift_tab_pty.py",  # sensei_tui.py in a real pty
    "test_shift_tab_direct.py",  # sensei_tui.py shift+tab
    "test_stale_block_record.py",  # master_ai.py block records
    "test_stall_fixes.py",  # master_ai.py + directive_xml_noise.py
    "test_tui_status_bar.py",  # master_ai.py + sensei_tui.py status bar
    "test_typed_dispatch.py",  # dispatch.py + master_ai.py
    "test_vision_fallbacks.py",  # master_ai.py vision fallbacks
    "test_webchat_mcp_call.py",  # stt_server.py + connections.py
    "test_xml_batched_directives.py",  # dispatch.py XML directives
    "tui_shift_tab_harness.py",  # helper for test_sensei_tui_shift_tab_pty.py, not a test
    "test_chores_auto.py",  # approval_queue.py + master_ai.py headless paths
    "test_run_command_terminal.py",  # master_ai.py run_command terminal isolation
    "test_model_labels.py",  # routing.py + stt_server.py + master_ai.py model labels
    # Pre-existing loose test files that exercise multiple modules/scripts.
    "test_ctx_status.py",
    "test_longjob_e2e.py",
    "test_opencode_go_model_filter.py",
    "test_overlay_drag.py",
    "test_skill_module_reload.py",
    "test_tahuti_open_surface.py",
    # Loose multi-module test files from before the mapper existed.
    "test_sensei_mouse_select.py",  # UI selection module plus helper tests
    "test_stt_bind_host.py",  # bind-host helper tests
    "test_task_list_context.py",  # task-list helper tests
    "test_provider_self_setup.py",  # provider setup helpers
    "test_plain_skill_errors.py",  # plain-skill error helpers
    # 2026-12-24 (Hermes): one module each, but the module already owns a
    # test_<module>.py, so these cannot follow the name rule.
    "test_web_suggestion.py",  # stt_server.py: the guess kept for the web chat
    "test_suggestive_thinking_compose.py",  # suggestive_thinking.py: the compose seam
    # 2026-12-24 (Claude): the running-agents bar above the input box.
    "test_subagent_status_bar.py",  # subagent_status.py + delegate_runner.py + sensei_tui.py
}

# Subdirectories under tests/ that are allowed (not name-mapped to a module).
ALLOWED_TEST_DIRS = {
    "__pycache__",
    ".pytest_cache",
    "fixtures",  # shared test fixtures
    "integration",  # cross-cutting integration tests
    "tools",  # mirrors scripts/tools/
    "_misc",  # tiny placeholder/self-describing tests
}


def _expected_module_for(test_name: str) -> str | None:
    m = re.match(r"test_(.+)\.py$", test_name)
    if not m:
        return None
    base = m.group(1)
    for c in (REPO_ROOT / f"{base}.py", REPO_ROOT / "scripts" / f"{base}.py"):
        if c.exists():
            return str(c.relative_to(REPO_ROOT))
    return None


def test_every_root_test_file_maps_to_a_source_module():
    """test_<module>.py at tests/ root maps to <module>.py (root or scripts/)."""
    unmapped = []
    for f in TESTS_ROOT.iterdir():
        if not f.is_file() or f.suffix != ".py" or f.name == "conftest.py":
            continue
        if f.name in KNOWN_UNMAPPED:
            continue
        if _expected_module_for(f.name) is None:
            unmapped.append(f.name)
    assert not unmapped, (
        "Loose test files with no matching source module:\n"
        + "\n".join(f"  tests/{n}" for n in unmapped)
        + "\nMove tool tests into tests/tools/ or fix the module name, "
        + "or add to KNOWN_UNMAPPED with a comment."
    )


def test_no_unexpected_directories():
    """Directories under tests/ must be an allowed subdir (no test-dir sprawl)."""
    unexpected = [
        e.name
        for e in TESTS_ROOT.iterdir()
        if e.is_dir() and e.name not in ALLOWED_TEST_DIRS
    ]
    assert not unexpected, (
        "Unexpected directories under tests/:\n"
        + "\n".join(f"  tests/{n}/" for n in unexpected)
        + "\nAdd to ALLOWED_TEST_DIRS with a comment, or remove."
    )


def test_tools_tests_live_in_tools_dir():
    """Tests importing scripts.tools.* live under tests/tools/."""
    misfiles = []
    for f in TESTS_ROOT.iterdir():
        if (
            not f.is_file()
            or f.suffix != ".py"
            or f.name
            in (
                "conftest.py",
                __name__.rsplit(".", 1)[-1] + ".py"
                if "." in __name__
                else "test_tests_tree_layout.py",
            )
        ):
            continue
        if "scripts.tools." in f.read_text(encoding="utf-8", errors="replace"):
            misfiles.append(f.name)
    assert not misfiles, (
        "These tests import scripts.tools.* but sit at tests/ root "
        "(move into tests/tools/):\n" + "\n".join(f"  tests/{n}" for n in misfiles)
    )


def test_tools_test_files_reference_real_modules():
    """Every tests/tools/test_*.py maps to an existing scripts/tools/*.py
    or an existing repo-root module (legacy placement kept on purpose)."""
    missing = []
    for f in (TESTS_ROOT / "tools").glob("test_*.py"):
        m = re.match(r"test_(.+)\.py$", f.name)
        if not m:
            continue
        base = m.group(1)
        if (
            not (REPO_ROOT / "scripts" / "tools" / f"{base}.py").exists()
            and not (REPO_ROOT / f"{base}.py").exists()
            and not (REPO_ROOT / "scripts" / f"{base}.py").exists()
        ):
            missing.append(f"{f.name} -> scripts/tools/{base}.py")
    assert not missing, "Missing tool source modules:\n" + "\n".join(missing)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
