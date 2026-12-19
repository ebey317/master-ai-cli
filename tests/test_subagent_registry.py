"""subagent_registry plugin loading must not reorder the host's import path."""

import sys
import textwrap

import subagent_registry


def test_plugin_path_insert_moves_behind_the_host(tmp_path, monkeypatch):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    # A module the host also has; if the plugin's folder stayed first it
    # would shadow the host's copy on the next import.
    (shadow / "shadowtarget_mod.py").write_text("WHO = 'shadow'\n")
    host = tmp_path / "host"
    host.mkdir()
    (host / "shadowtarget_mod.py").write_text("WHO = 'host'\n")
    (plugins / "pathy.py").write_text(
        textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {str(shadow)!r})
            import shadowtarget_mod as _probe  # the plugin's own import still works
            NAME = "pathy_probe"
            DESCRIPTION = "test plugin"
            def run(task, context=None):
                return {{"ok": True, "who": _probe.WHO}}
            """
        )
    )
    monkeypatch.setattr(sys, "path", [str(host)] + list(sys.path))
    sys.modules.pop("shadowtarget_mod", None)
    try:
        subagent_registry.discover(plugins)
        assert sys.path[0] == str(host)
        assert sys.path[-1] == str(shadow)
        sys.modules.pop("shadowtarget_mod", None)
        import shadowtarget_mod

        assert shadowtarget_mod.WHO == "host"
    finally:
        sys.modules.pop("shadowtarget_mod", None)
        sys.modules.pop("subagent_pathy", None)


def test_plugin_that_adds_nothing_leaves_path_alone(tmp_path, monkeypatch):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    (plugins / "quiet.py").write_text(
        'NAME = "quiet_probe"\nDESCRIPTION = "x"\ndef run(task, context=None):\n    return {}\n'
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    subagent_registry.discover(plugins)
    sys.modules.pop("subagent_quiet", None)
    assert sys.path == before
