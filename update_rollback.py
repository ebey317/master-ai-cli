"""Update snapshots and rollback for the Master AI CLI.

``master-ai update`` snapshots the current commit before pulling, so a failed
or unwanted update can be reversed. ``master-ai rollback`` restores the newest
snapshot. The update source is read-only: this module never pushes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path


def _releases_root() -> Path:
    return Path(
        os.environ.get(
            "MASTER_AI_RELEASES",
            str(Path.home() / ".master_ai_releases"),
        )
    )


def _git(repo: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _sha(repo: Path) -> str:
    r = _git(repo, "rev-parse", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def _clean(repo: Path) -> bool:
    r = _git(repo, "status", "--porcelain")
    return r.returncode == 0 and not r.stdout.strip()


def snapshot_release(
    repo: Path | str, label: str = "pre-update"
) -> tuple[bool, str, Path | None]:
    """Archive the current HEAD into ~/.master_ai_releases/<ts>-<sha>.

    Returns (ok, message, release_dir). The archive contains tracked files
    only; that is the version a rollback should restore.
    """
    repo = Path(repo)
    if not _git(repo, "rev-parse", "--is-inside-work-tree").returncode == 0:
        return False, "not a git repository", None
    sha = _sha(repo)
    if not sha:
        return False, "could not read the current commit", None
    root = _releases_root()
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    rel = root / f"{stamp}-{sha}"
    if rel.exists():
        rel = root / f"{stamp}-{sha}-{os.getpid()}"
    rel.mkdir()
    archive = rel / "release.tar.gz"
    r = _git(repo, "archive", "--format=tar.gz", "-o", str(archive), "HEAD")
    if r.returncode != 0:
        shutil.rmtree(rel, ignore_errors=True)
        return False, "could not snapshot the current version", None
    manifest = {
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "sha": sha,
        "label": label,
        "archive": archive.name,
        "repo": str(repo),
    }
    (rel / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return True, f"previous version {sha} saved", rel


def latest_release(repo: Path | str | None = None) -> Path | None:
    root = _releases_root()
    if not root.exists():
        return None
    releases = [
        p for p in root.iterdir() if p.is_dir() and (p / "manifest.json").exists()
    ]
    if not releases:
        return None
    if repo is not None:
        # Prefer a snapshot taken from this repo; if none, fall back to newest.
        mine = [
            p
            for p in releases
            if json.loads((p / "manifest.json").read_text()).get("repo")
            == str(Path(repo).resolve())
        ]
        if mine:
            releases = mine
    return max(releases, key=lambda p: p.name)


def rollback_release(
    repo: Path | str,
    release: Path | str | None = None,
) -> tuple[bool, str]:
    """Restore the newest (or named) snapshot over this repo.

    Refuses on a dirty work tree so a rollback cannot silently discard local
    work. Uses git reset --hard to the snapshot commit, which restores every
    tracked file and the index; untracked files are left alone.
    """
    repo = Path(repo)
    if not _git(repo, "rev-parse", "--is-inside-work-tree").returncode == 0:
        return False, "not a git repository"
    if not _clean(repo):
        return False, (
            "Local changes would be discarded by a rollback — commit or stash "
            "them first, then re-run."
        )
    rel = Path(release) if release else latest_release(repo)
    if rel is None or not rel.exists():
        return False, "No previous version to roll back to."
    try:
        manifest = json.loads((rel / "manifest.json").read_text(encoding="utf-8"))
        sha = manifest["sha"]
    except Exception:
        return False, f"snapshot {rel.name} is unreadable"
    r = _git(repo, "reset", "--hard", sha)
    if r.returncode != 0:
        return False, (r.stdout + r.stderr).strip() or "rollback failed"
    after = _sha(repo)
    return True, f"rolled back to {sha} (from {rel.name})"


def update_with_rollback(
    repo: Path | str | None = None,
) -> tuple[bool, str]:
    """Snapshot current HEAD, fast-forward pull, and report rollback availability.

    Returns (ok, message). On failure the snapshot is kept so the operator can
    roll back; on success the message names the new commit and the previous
    release.
    """
    repo = Path(repo or os.path.dirname(os.path.realpath(__file__)))
    if not _git(repo, "rev-parse", "--is-inside-work-tree").returncode == 0:
        return False, "not a git repository"
    dirty = _git(repo, "status", "--porcelain", "--", "master_ai.py").stdout.strip()
    if dirty:
        return False, (
            "Local changes to master_ai.py would be overwritten by an update — "
            "resolve or stash them first, then re-run."
        )
    before = _sha(repo)
    ok, msg, rel = snapshot_release(repo, "pre-update")
    if not ok or rel is None:
        return False, msg
    r = _git(repo, "pull", "--ff-only")
    if r.returncode != 0:
        detail = (r.stdout + r.stderr).strip()
        low = detail.lower()
        if any(
            word in low
            for word in (
                "could not read from remote",
                "could not resolve host",
                "connection timed out",
                "network is unreachable",
                "temporary failure in name resolution",
                "no such host",
            )
        ):
            return False, (
                "No network or update source reachable. Nothing was changed. "
                f"Previous version {before} is saved; run: master-ai rollback"
            )
        return False, (
            detail + "\nUpdate failed — repo may have diverged from origin. "
            f"Not applied. Previous version {before} is saved; "
            "run: master-ai rollback"
        )
    after = _sha(repo)
    if before == after:
        return True, f"Already up to date. Previous version {before} is saved."
    return (
        True,
        f"Updated {before} -> {after}. Previous version {before} is saved; "
        f"run: master-ai rollback to undo it.",
    )
