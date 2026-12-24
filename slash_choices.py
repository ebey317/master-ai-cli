"""Real values for slash commands that need a name, so you pick instead of type.

2026-12-20 (Lijah): "when I have an option, I don't like how I get to choose the
option" -- and he has said before he does not want to type to choose. Hermes
completes a command's argument for you; this does the same for the Sensei
commands whose argument already exists somewhere: skill drafts, subagents,
hooks and open tasks. Each source returns [(value, what it is)], newest
source of truth first; an empty list means "nothing to pick", and the caller
falls back to the old typed flow.
"""

from __future__ import annotations

from collections.abc import Callable

HINT_CHARS = 70

# Commands where the picked name is not the whole command: pick the name, then
# type the rest (a subagent needs a task after its name).
_NEEDS_MORE_TEXT = {"agents run"}


def _short(text: object) -> str:
    return " ".join(str(text or "").split())[:HINT_CHARS]


def _drafts() -> list[tuple[str, str]]:
    import idle_reflect

    return [
        (d.name, _short(idle_reflect.draft_info(d.name)["plain"] or d.description))
        for d in idle_reflect.list_drafts()
    ]


def _auto_added() -> list[tuple[str, str]]:
    import idle_reflect

    return [
        (str(d["name"]), _short(d.get("plain") or d.get("description")))
        for d in idle_reflect.list_auto_added()
    ]


def _reviews() -> list[tuple[str, str]]:
    import idle_reflect

    return [
        (f.id, _short(f"{f.target}: {f.reason}")) for f in idle_reflect.list_findings()
    ]


def _notes() -> list[tuple[str, str]]:
    import idle_reflect

    return [(nid, _short(fact)) for nid, fact in idle_reflect.list_notes()]


def _subagents() -> list[tuple[str, str]]:
    import subagent_registry

    return [(a.name, _short(a.description)) for a in subagent_registry.list_subagents()]


def _hooks(enabled: bool) -> Callable[[], list[tuple[str, str]]]:
    def source() -> list[tuple[str, str]]:
        import hooks

        # enable lists the hooks that are off; disable lists the ones that are on
        return [
            (h.id, _short(h.kind))
            for h in hooks.list_hooks()
            if bool(h.enabled) == enabled
        ]

    return source


def _open_tasks() -> list[tuple[str, str]]:
    import master_ai

    # `task done N` counts N across the WHOLE list, finished tasks included, so the
    # value shown is the position in the full list, not among the open ones.
    return [
        (str(i), _short(t.get("text")))
        for i, t in enumerate(master_ai.load_tasks(), start=1)
        if not t.get("done")
    ]


SOURCES: dict[str, Callable[[], list[tuple[str, str]]]] = {
    "skill inbox drop": _drafts,
    "skill inbox save": _drafts,
    "skill inbox show": _drafts,
    "skill inbox undo": _auto_added,
    "note inbox drop": _notes,
    "note inbox save": _notes,
    "review inbox drop": _reviews,
    "agents inspect": _subagents,
    "agents run": _subagents,
    "hooks enable": _hooks(enabled=False),
    "hooks disable": _hooks(enabled=True),
    "task done": _open_tasks,
}


def choices_for(command: str) -> list[tuple[str, str]]:
    """[(value, hint)] for a command that needs a name; [] if there is nothing to pick."""
    source = SOURCES.get((command or "").strip().lower().lstrip("/"))
    if source is None:
        return []
    try:
        return list(source())
    except Exception:  # noqa: BLE001 - a broken source must never break the menu
        return []


def needs_more_text(command: str) -> bool:
    return (command or "").strip().lower().lstrip("/") in _NEEDS_MORE_TEXT
