"""Recognise recursive deletes in every spelling, and decide how to gate them.

2026-12-12: Lijah said yes to deleting a project folder. `rm -rf <path>` hit
the hard block (the "rm -rf /" pattern matched any absolute path), so the
model re-ran the same delete as `python3 -c "shutil.rmtree(...)"`, which the
block did not recognise, through auto-flow with no card, and saved a memory
telling itself to do that every time.

The rule now:
- A recursive delete is recognised however it is spelled: rm -r/-R/
  --recursive, find ... -delete, find ... -exec rm, shutil.rmtree,
  os.removedirs, fs.rmSync/rmdirSync(..., recursive), FileUtils.rm_rf.
- Deleting a protected location (/, a top-level system dir, your home
  folder or anything above it, ~/.ssh and friends) is hard-blocked in every
  spelling.
- Deleting any other named path always shows the approval card: never
  auto-flow, never on the "always" list.
"""

from __future__ import annotations

import os
import re
import shlex

_SPLIT = re.compile(r"\s*(?:;|&&|\|\||\|)\s*")
_INTERP = [
    re.compile(r"shutil\.rmtree\(\s*(?:[rbuf]?)['\"]([^'\"]+)['\"]"),
    re.compile(r"os\.removedirs\(\s*['\"]([^'\"]+)['\"]"),
    re.compile(r"\brm(?:dir)?Sync\(\s*['\"]([^'\"]+)['\"][^)]*recursive\s*:\s*true"),
    re.compile(r"FileUtils\.rm_r[f]?\(\s*['\"]([^'\"]+)['\"]"),
    re.compile(r"\brm_rf\(\s*['\"]([^'\"]+)['\"]"),
]
# Paths whose loss would wreck the machine or leak/lose keys.
_PROTECTED_UNDER_HOME = {
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
    ".local",
    ".master_ai_keys",
}


def _rm_targets(tokens: list[str]) -> list[str] | None:
    if not tokens:
        return None
    if tokens[0] == "sudo":
        tokens = tokens[1:]
    if not tokens:
        return None
    word = os.path.basename(tokens[0])
    if word == "rm":
        flags = [t for t in tokens[1:] if t.startswith("-")]
        recursive = any(
            t in ("--recursive",) or (not t.startswith("--") and re.search(r"[rR]", t))
            for t in flags
        )
        if not recursive:
            return None
        return [t for t in tokens[1:] if not t.startswith("-")]
    if word == "find":
        rest = tokens[1:]
        if "-delete" in rest or (
            "-exec" in rest and any(os.path.basename(t) == "rm" for t in rest)
        ):
            paths = [t for t in rest if not t.startswith("-")][:1]
            return paths or ["."]
    return None


def targets(cmd: str) -> list[str] | None:
    """Paths a command would recursively delete, or None if it isn't one."""
    found: list[str] = []
    hit = False
    for seg in _SPLIT.split(cmd or ""):
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        t = _rm_targets(toks)
        if t is not None:
            hit = True
            found += t
    for rx in _INTERP:
        for m in rx.finditer(cmd or ""):
            hit = True
            found.append(m.group(1))
    return found if hit else None


def _norm(path: str) -> str:
    p = os.path.expandvars(os.path.expanduser(path.strip()))
    p = re.sub(r"(/\*+)+$", "", p) or "/"  # "dir/*" wipes dir's contents
    if p in ("*", ".", ""):
        p = os.getcwd()
    return os.path.normpath(os.path.abspath(p))


def protected(path: str, home: str | None = None) -> bool:
    home = os.path.normpath(home or os.path.expanduser("~"))
    p = _norm(path)
    if p == "/" or p.count("/") <= 1:  # "/" and top-level dirs like /usr
        return True
    if home == p or home.startswith(p.rstrip("/") + "/"):  # home or above it
        return True
    rel = os.path.relpath(p, home)
    if not rel.startswith(".."):
        top = rel.split(os.sep)[0]
        if top in _PROTECTED_UNDER_HOME:
            return True
    return False


def decide(cmd: str) -> tuple[str, list[str]]:
    """('none' | 'block' | 'ask', targets)."""
    t = targets(cmd)
    if t is None:
        return "none", []
    if not t or any(protected(x) for x in t):
        return "block", t
    return "ask", t
