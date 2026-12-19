"""Restore points before file-changing actions.

Checkpoints are plain copies, not git stashes: the touched files are copied
under ``~/.master_ai_checkpoints/<session>/<n>/files`` and a manifest records
the original path, size, hash, and whether the file existed. Rewind restores
only the paths in that manifest, so files outside the touched set cannot be
changed. A checkpoint before CREATE also records "did not exist", which lets
rewind remove a file the action created.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any


def _root() -> Path:
    """Read the root per call so tests can point HOME/MASTER_AI_CHECKPOINTS at a temp dir."""
    return Path(
        os.environ.get(
            "MASTER_AI_CHECKPOINTS",
            str(Path.home() / ".master_ai_checkpoints"),
        )
    )


def session_id() -> str:
    """Stable per-session id; SENSEI_SESSION_ID is set by the live TUI/CLI when known."""
    return (
        os.environ.get("SENSEI_SESSION_ID")
        or os.environ.get("MASTER_AI_SESSION_ID")
        or "default"
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def checkpoint(
    session: str | None,
    paths: list[str | os.PathLike[str]],
    label: str = "",
) -> Path:
    """Copy ``paths`` into a new restore point and return its directory.

    Missing paths are recorded with ``existed=False``; they are not copied.
    The checkpoint number is one greater than the highest existing number in
    the session directory, so concurrent/rerun callers get distinct points.
    """
    sid = session or session_id()
    root = _root() / sid
    root.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.name) for p in root.iterdir() if p.is_dir() and p.name.isdigit()]
    n = (max(numbers) if numbers else 0) + 1
    cp = root / str(n)
    cp.mkdir()
    files = cp / "files"
    files.mkdir()

    entries: list[dict[str, Any]] = []
    for i, raw in enumerate(paths):
        p = Path(raw).expanduser()
        existed = p.exists()
        entry: dict[str, Any] = {
            "path": str(p.resolve()),
            "existed": existed,
            "index": i,
        }
        if existed:
            data = p.read_bytes()
            rel = f"files/{i}"
            (files / f"{i}").write_bytes(data)
            entry.update(
                {
                    "bytes": len(data),
                    "sha256": _sha256(data),
                    "relative": rel,
                }
            )
        entries.append(entry)

    manifest = {
        "id": n,
        "session": sid,
        "created": _iso(),
        "label": label,
        "files": entries,
    }
    (cp / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return cp


def list_checkpoints(
    session: str | None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Return the newest checkpoints first, with enough detail for a menu."""
    sid = session or session_id()
    root = _root() / sid
    if not root.exists():
        return []
    out: list[dict[str, Any]] = []
    for cp in sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name.isdigit()),
        key=lambda p: int(p.name),
        reverse=True,
    )[: max(0, limit)]:
        try:
            manifest = json.loads((cp / "manifest.json").read_text(encoding="utf-8"))
        except Exception:
            continue
        paths = [str(f.get("path", "")) for f in manifest.get("files", [])]
        out.append(
            {
                "id": int(cp.name),
                "created": manifest.get("created", ""),
                "label": manifest.get("label", ""),
                "paths": paths,
                "count": len(paths),
            }
        )
    return out


def rewind(
    session: str | None,
    checkpoint_id: int | str,
) -> tuple[bool, str]:
    """Restore one checkpoint, touching only the files it recorded.

    Returns (ok, message). If a recorded file did not exist before the
    checkpoint and now exists, it is removed; if it existed, its old bytes
    are written back. Parent directories are only created when the checkpoint
    says the file existed, so restoring cannot invent new directories.
    """
    sid = session or session_id()
    try:
        cp_id = int(checkpoint_id)
    except (TypeError, ValueError):
        return False, "checkpoint id must be a number"
    cp = _root() / sid / str(cp_id)
    try:
        manifest = json.loads((cp / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return False, f"checkpoint {cp_id} not found"
    if manifest.get("session") not in (None, sid):
        return False, "checkpoint belongs to a different session"

    errors: list[str] = []
    for entry in manifest.get("files", []):
        raw_path = str(entry.get("path", ""))
        if not raw_path:
            continue
        p = Path(raw_path)
        try:
            if not entry.get("existed"):
                if p.exists():
                    p.unlink()
                continue
            rel = entry.get("relative")
            if not rel:
                raise ValueError("missing stored file")
            data = (cp / rel).read_bytes()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        except Exception as e:
            errors.append(f"{raw_path}: {e}")
    if errors:
        return False, "rewind partially failed: " + "; ".join(errors)
    return (
        True,
        f"restored checkpoint {cp_id} ({len(manifest.get('files', []))} file(s))",
    )


def last_checkpoint(session: str | None = None) -> Path | None:
    """Most recent checkpoint for a session, or None."""
    cps = list_checkpoints(session, 1)
    return _root() / (session or session_id()) / str(cps[0]["id"]) if cps else None
