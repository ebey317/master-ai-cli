"""Plain-words plan letters and the Go ahead / Edit / Stop decision menu.

The letter is a view of the real plan, not a second plan: it is built from
the same step list, and a check fails closed to a deterministic fallback if
a step does not appear in the letter. No keys are printed.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import secret_redact
from settings_menu import ChoiceMenu

_KEY_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{8,}|tp-[A-Za-z0-9_-]{8,}|"
    r"(?:api[_-]?key|token|secret)\s*[:=]\s*\S+)",
    re.I,
)
_CODE_FENCE_RE = re.compile(r"```")
_ABS_PATH_RE = re.compile(r"(?<![\w/])/(?:[^\s:`'\"<>]+/)+[^\s:`'\"<>]+")


def _one_sentence(text: str, limit: int = 220) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return "this task"
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:") + "..."


def _shorten_paths(text: str) -> str:
    """Replace long absolute paths with the final path component."""

    def repl(m: re.Match) -> str:
        parts = [p for p in m.group(0).split("/") if p]
        return parts[-1] if parts else m.group(0)

    return _ABS_PATH_RE.sub(repl, text)


def _clean_step(step: str) -> str:
    step = (step or "").strip()
    step = re.sub(r"^\s*(?:RUN|READ|CREATE|EDIT):\s*", "", step, flags=re.I)
    step = step.replace("```", "")
    step = _shorten_paths(step)
    step = re.sub(r"\s+", " ", step).strip()
    return step


def _parse_steps(plan_text: str) -> list[str]:
    lines = [ln.strip() for ln in (plan_text or "").splitlines() if ln.strip()]
    steps: list[str] = []
    for ln in lines:
        m = re.match(r"^(?:\d+[\).)]\s*|[-*•]\s+)(.*\S)$", ln)
        if m:
            steps.append(_clean_step(m.group(1)))
    # De-duplicate while keeping order, and cap at 8.
    seen: set[str] = set()
    out: list[str] = []
    for s in steps:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out[:8]


def _risk_note(steps: list[str]) -> str:
    joined = " ".join(steps).lower()
    risks: list[str] = []
    if re.search(r"\b(?:http|https|www\.|internet|online)\b", joined):
        risks.append("one step touches the internet")
    if re.search(r"\b(?:delete|remove|overwrite|unlink|rm\s+-)\b", joined):
        risks.append("one step deletes or overwrites something")
    if re.search(r"\b(?:install|restart|service|key|login|password)\b", joined):
        risks.append("one step installs, restarts, or uses a login/key")
    if not risks:
        return "Everything stays in your own files unless a step says otherwise."
    return "; ".join(risks).capitalize() + ". I will say what it is before doing it."


def _body(steps: list[str], request: str) -> str:
    if not steps:
        steps = ["Review the request before changing anything."]
    lines = ["Dear Lijah,", ""]
    lines.append(f"You asked me to: {_one_sentence(request)}")
    lines.append("")
    lines.append("WHAT I'LL DO")
    for i, step in enumerate(steps, 1):
        lines.append(f"{i}. {step}")
    lines.append("")
    lines.append("WHERE")
    lines.append(_risk_note(steps))
    lines.append("")
    lines.append("WHY this way")
    lines.append(
        "I chose the direct path that does what you asked without a larger rewrite. "
        "The alternative would add steps and risk without a clear need."
    )
    lines.append("")
    lines.append("HOW LONG and WHAT IT COSTS")
    lines.append(
        "Roughly one short run. This uses the current model and plan; no extra spend is assumed."
    )
    lines.append("")
    lines.append("WHAT COULD GO WRONG and how it can be undone")
    lines.append(
        "If a step fails, I stop and ask before doing more. I will not delete or overwrite "
        "something unless the step says so, and I will say what is at risk first."
    )
    lines.append("")
    lines.append("WHO")
    lines.append("Me, with any helpers named in the steps.")
    lines.append("")
    lines.append("Want me to go ahead, change something, or stop?")
    return "\n".join(lines)


def _check(letter: str, steps: list[str]) -> list[str]:
    problems: list[str] = []
    if _CODE_FENCE_RE.search(letter):
        problems.append("code fence")
    if _KEY_RE.search(letter):
        problems.append("key-like string")
    lowered = letter.lower()
    for step in steps:
        words = [
            w
            for w in re.findall(r"[A-Za-z]{3,}", step.lower())
            if w not in {"with", "this", "that", "from", "your", "the"}
        ]
        if len(words) >= 3:
            hits = sum(1 for w in words if w in lowered)
            if hits < min(3, len(words)):
                problems.append(f"step not represented: {step[:60]}")
    return problems


def build_letter(plan_text: str, request: str) -> tuple[str, list[str], bool]:
    steps = _parse_steps(plan_text)
    letter = _body(steps, request)
    letter = secret_redact.redact_secrets(letter)
    problems = _check(letter, steps)
    if problems:
        letter = _fallback_letter(steps, request)
        letter = secret_redact.redact_secrets(letter)
        return letter, steps, False
    return letter, steps, True


def _fallback_letter(steps: list[str], request: str) -> str:
    if not steps:
        steps = ["Review the request before changing anything."]
    lines = ["Dear Lijah,", ""]
    lines.append(f"You asked me to: {_one_sentence(request)}")
    lines.append("")
    lines.append("WHAT I'LL DO")
    for i, step in enumerate(steps, 1):
        lines.append(f"{i}. {step}")
    lines.append("")
    lines.append("WHERE")
    lines.append(
        "This stays in your own files unless a step names an outside app or the internet."
    )
    lines.append("")
    lines.append("WHY this way")
    lines.append("The direct path is the smallest safe way to do what you asked.")
    lines.append("")
    lines.append("HOW LONG and WHAT IT COSTS")
    lines.append(
        "Roughly one short run, using the current model and plan; no extra spend is assumed."
    )
    lines.append("")
    lines.append("WHAT COULD GO WRONG and how it can be undone")
    lines.append(
        "If a step fails, I stop and ask before doing more. Nothing is deleted unless a step says so."
    )
    lines.append("")
    lines.append("WHO")
    lines.append("Me, with any helpers named in the steps.")
    lines.append("")
    lines.append("Want me to go ahead, change something, or stop?")
    return "\n".join(lines)


def choice_menu(on_choice: Callable[[str], None]) -> ChoiceMenu:
    """The keyboard-only decision: Left/Right choose, Enter selects, Esc stops.

    The default row is Stop so a bare Enter cannot run a plan by accident;
    Right/Right/Enter lands on Go ahead.
    """
    return ChoiceMenu(
        " Plan decision ",
        [
            ("Stop", "stop"),
            ("Edit", "edit"),
            ("Go ahead", "go"),
        ],
        on_choice,
    )
