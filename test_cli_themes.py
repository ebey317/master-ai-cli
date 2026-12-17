"""Tests for the four CLI skins and /theme persistence/repaint."""

from __future__ import annotations

import cli_theme
from cli_theme import CLI_THEMES, load_cli_theme, save_cli_theme


def test_web_skin_palettes_match_the_web_app():
    master = CLI_THEMES["master-ai"]
    assert master.background == "#070907"
    assert master.surface == "#0d1612"
    assert master.text == "#f2ead9"
    assert master.accent == "#0d6a56"
    assert master.accent_hover == "#12806a"

    assert CLI_THEMES["charizard"].accent == "#fb923c"
    assert CLI_THEMES["charizard"].accent_hover == "#f97316"
    assert CLI_THEMES["poseidon"].accent == "#0ea5e9"
    assert CLI_THEMES["poseidon"].accent_hover == "#0284c7"
    assert CLI_THEMES["mono"].accent == "#cccccc"
    assert CLI_THEMES["mono"].accent_hover == "#999999"


def test_theme_names_are_the_four_web_skins():
    assert set(cli_theme.cli_theme_names()) == {
        "master-ai",
        "charizard",
        "poseidon",
        "mono",
    }


def test_theme_roundtrip_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_theme, "THEME_FILE", tmp_path / "theme")

    assert load_cli_theme().name == "master-ai"
    assert save_cli_theme("poseidon") is True
    assert load_cli_theme().name == "poseidon"
    assert save_cli_theme("nope") is False
    (tmp_path / "theme").write_text("not-a-skin\n", encoding="utf-8")
    assert load_cli_theme().name == "master-ai"


def test_theme_is_registered():
    from command_registry import COMMANDS

    assert (
        "theme",
        "switch CLI skin: master-ai/charizard/poseidon/mono",
        False,
        "settings",
    ) in COMMANDS


def test_sensei_app_set_theme_repaints_with_skin(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_theme, "THEME_FILE", tmp_path / "theme")
    from sensei_tui import SenseiApp

    app = SenseiApp()
    assert app.set_theme("charizard") is True
    assert app._theme.name == "charizard"

    plan = app._build_style("plan").get_attrs_for_style_str("class:frame")
    assert plan.color == "fb923c"

    dialog = app._build_style("plan").get_attrs_for_style_str("class:dialog")
    assert dialog.bgcolor == "1a1a2e"

    selected = app._build_style("plan").get_attrs_for_style_str("class:radio-selected")
    assert selected.color == "fb923c"
    assert selected.bgcolor == "fb923c"


def test_theme_command_persists_and_repaints(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli_theme, "THEME_FILE", tmp_path / "theme")
    import master_ai

    class FakeApp:
        def __init__(self) -> None:
            self.theme = None

        def set_theme(self, name: str) -> bool:
            self.theme = name
            return cli_theme.save_cli_theme(name)

    fake = FakeApp()
    monkeypatch.setattr(master_ai, "_SENSEI_APP", fake)

    master_ai._handle_theme("theme poseidon", "theme poseidon")
    out = capsys.readouterr().out
    assert "Poseidon" in out
    assert fake.theme == "poseidon"
    assert load_cli_theme().name == "poseidon"

    master_ai._handle_theme("theme nope", "theme nope")
    assert "Unknown CLI skin" in capsys.readouterr().out
