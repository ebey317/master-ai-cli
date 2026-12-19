"""The CLI help must name only commands a buyer actually has.

Regression for the shipped help text that advertised `master-ai`, an
executable the installer never creates. The test runs the real --help path,
then resolves each bare command the help names against a throwaway install.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = "#!/bin/bash\nexit 0\n"


def _run_help_with_installed_commands(tmp_path: Path) -> tuple[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    # Mirror the two launchers install.sh creates. `master-ai` is deliberately
    # absent: that is the command the old help advertised.
    for name in ("master", "sensei"):
        launcher = bin_dir / name
        launcher.write_text(LAUNCHER)
        launcher.chmod(0o755)

    env = os.environ.copy()
    env["HOME"] = str(home)
    # Buyer PATH: the two installed launchers plus system tools. The developer
    # box has a legacy `master-ai` pip script; a buyer does not, so do not let
    # that accidental executable satisfy the check.
    env["PATH"] = os.pathsep.join([str(bin_dir), "/usr/bin", "/bin", "/usr/local/bin"])
    env["TERM"] = "dumb"

    proc = subprocess.run(
        [sys.executable, str(REPO / "master_ai.py"), "--help"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return proc.stdout + proc.stderr, env["PATH"]


def _named_commands(output: str) -> list[str]:
    """Bare command names the help tells the reader to run."""
    names: list[str] = []
    usage = re.search(r"(?m)^usage:\s+(\S+)", output)
    if usage:
        names.append(usage.group(1))
    for span in re.findall(r"`([^`]+)`", output):
        if re.fullmatch(r"[A-Za-z0-9_.-]+", span) and not span.startswith("-"):
            names.append(span)
    return names


def test_help_names_only_commands_that_exist(tmp_path: Path) -> None:
    output, path = _run_help_with_installed_commands(tmp_path)

    assert "master-ai" not in output, (
        "help still advertises the nonexistent master-ai command"
    )
    names = _named_commands(output)
    assert names, "help did not name any command"
    missing = [name for name in names if shutil.which(name, path=path) is None]
    assert not missing, f"help names commands that do not exist: {missing}"
