"""The buyer package leaves out secrets and developer caches.

Regression (2026-12-19): pack_for_sale.sh copied .mypy_cache (and would copy
.pytest_cache, htmlcov, ...) into the buyer package; one build reached
115 MB and filled the disk mid-pack. The exclude list is a declarative
artifact consumed by rsync, so the test runs the real consumer -- rsync
--exclude-from=pack_excludes.txt, the exact flag pack_for_sale.sh uses -- on
a sample tree and checks what lands in the stage.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXCLUDES = ROOT / "pack_excludes.txt"

SHIPPED = ["master_ai.py", "install.sh", "docs/guide.md"]
LEFT_OUT = [
    ".mypy_cache/3.10/numpy/x.json",
    ".pytest_cache/v/cache/nodeids",
    ".ruff_cache/0.1/a",
    "htmlcov/index.html",
    ".coverage",
    "__pycache__/m.cpython-310.pyc",
    ".master_ai_keys",
    ".git/HEAD",
    "dist/old.tar.gz",
    "app.log",
]


@pytest.mark.skipif(not shutil.which("rsync"), reason="rsync unavailable")
def test_stage_keeps_the_program_and_drops_caches_and_secrets(tmp_path):
    src, stage = tmp_path / "repo", tmp_path / "stage"
    for rel in SHIPPED + LEFT_OUT:
        f = src / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    subprocess.run(
        ["rsync", "-a", f"--exclude-from={EXCLUDES}", f"{src}/", f"{stage}/"],
        check=True,
    )
    for rel in SHIPPED:
        assert (stage / rel).exists(), rel
    for rel in LEFT_OUT:
        assert not (stage / rel).exists(), rel
