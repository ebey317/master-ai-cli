"""CLI skin palettes that mirror the web app skins.

The terminal cannot carry a font or layout, but it can carry the same
colors: background, surface, text, muted ink, accent, and the hover edge.
`master-ai` is the full dark skin from the web app. The other three are the
web app's dark base palette with each skin's accent (charizard ember,
poseidon water, mono graphite).

Persisted in ~/.master_ai_theme as one theme name. `load_cli_theme` is
fail-open: a missing, empty, or unknown name falls back to `master-ai`
rather than leaving the TUI unstyled.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

THEME_FILE = Path.home() / ".master_ai_theme"


@dataclass(frozen=True)
class CliTheme:
    name: str
    label: str
    description: str
    background: str
    surface: str
    text: str
    muted: str
    faint: str
    accent: str
    accent_hover: str
    accent_text: str
    border: str
    code_bg: str
    input_bg: str


# Web skin values, 2026-12-17. master-ai uses the full :root[data-skin=
# "master-ai"] block; the other three use the shared dark base plus their
# --accent/--accent-hover override.
CLI_THEMES: dict[str, CliTheme] = {
    "master-ai": CliTheme(
        name="master-ai",
        label="Master AI",
        description="obsidian board with jade accent and gold ink",
        background="#070907",
        surface="#0d1612",
        text="#f2ead9",
        muted="#c8a96a",
        faint="#6b6558",
        accent="#0d6a56",
        accent_hover="#12806a",
        accent_text="#f2ead9",
        border="#343b33",
        code_bg="#0a1310",
        input_bg="#0d1612",
    ),
    "charizard": CliTheme(
        name="charizard",
        label="Charizard",
        description="ember orange on dark slate",
        background="#0d0d1a",
        surface="#1a1a2e",
        text="#fff8dc",
        muted="#c0c0c0",
        faint="#8b8f98",
        accent="#fb923c",
        accent_hover="#f97316",
        accent_text="#fb923c",
        border="#2a2a45",
        code_bg="#1a1a2e",
        input_bg="#1a1a2e",
    ),
    "poseidon": CliTheme(
        name="poseidon",
        label="Poseidon",
        description="deep water blue on dark slate",
        background="#0d0d1a",
        surface="#1a1a2e",
        text="#fff8dc",
        muted="#c0c0c0",
        faint="#8b8f98",
        accent="#0ea5e9",
        accent_hover="#0284c7",
        accent_text="#0ea5e9",
        border="#2a2a45",
        code_bg="#1a1a2e",
        input_bg="#1a1a2e",
    ),
    "mono": CliTheme(
        name="mono",
        label="Mono",
        description="neutral graphite",
        background="#0d0d1a",
        surface="#1a1a2e",
        text="#fff8dc",
        muted="#c0c0c0",
        faint="#8b8f98",
        accent="#cccccc",
        accent_hover="#999999",
        accent_text="#cccccc",
        border="#2a2a45",
        code_bg="#1a1a2e",
        input_bg="#1a1a2e",
    ),
}

DEFAULT_THEME = "master-ai"


def cli_theme_names() -> Iterable[str]:
    """Valid theme names, in skin order."""
    return (DEFAULT_THEME, "charizard", "poseidon", "mono")


def load_cli_theme() -> CliTheme:
    """Return the saved theme, or master-ai when nothing valid is stored."""
    try:
        raw = THEME_FILE.read_text(encoding="utf-8").strip().lower()
    except (OSError, UnicodeDecodeError):
        return CLI_THEMES[DEFAULT_THEME]
    return CLI_THEMES.get(raw, CLI_THEMES[DEFAULT_THEME])


def save_cli_theme(name: str) -> bool:
    """Persist a theme name. Returns False for unknown names."""
    key = name.strip().lower()
    if key not in CLI_THEMES:
        return False
    try:
        THEME_FILE.write_text(key + "\n", encoding="utf-8")
        return True
    except OSError:
        return False
