"""Remove a model's thinking-out-loud from the reply the user sees.

Some models write their private deliberation straight into the answer during
long tool loops (2026-12-12, real thread: "Wait - the sandbox hides...",
"Should I emit a directive? The prompt says...", "Hmm, but I've already burned
many rounds", "Actually I should be careful"). This drops those paragraphs from
the DISPLAY only; the raw reply that directives are parsed from is untouched.

Conservative on purpose: a paragraph is dropped only when it OPENS like
self-talk or talks about its own prompt/instructions/rounds. Code blocks and
paragraphs carrying a directive (RUN:/READ:/CREATE:/EDIT:/RUNTERM:) are always
kept, and if everything would be dropped the original text is returned.
"""

from __future__ import annotations

import re

_OPENERS = re.compile(
    r"^(?:wait(?![\w-])|hmm+(?![\w-])|actually(?![\w-])|on second thought|hold on(?![\w-])|should i(?![\w-])|"
    r"but the (?:instruction|instructions|prompt|rules?)(?![\w-])|"
    r"the (?:prompt|instruction|instructions) says(?![\w-])|"
    r"let me (?:report|think|reconsider|re-?check my|try one|do one final|be careful)(?![\w-])|"
    r"i should be careful|i(?:'ve| have) already (?:burned|done|used|had)(?![\w-])|"
    r"ok(?:ay)?,? so(?![\w-]))",
    re.IGNORECASE,
)
_META = re.compile(
    r"\b(?:the (?:prompt|instruction|instructions) says|emit (?:a|the|one) (?:directive|run)|"
    r"burned (?:many|several|a lot of) rounds|i've had many directives)\b",
    re.IGNORECASE,
)
_DIRECTIVE = re.compile(r"^\s*(?:RUN|RUNTERM|READ|CREATE|EDIT)\s*:", re.MULTILINE)


def _paragraphs(text: str) -> list[str]:
    """Split on blank lines, keeping fenced code blocks whole."""
    out: list[str] = []
    cur: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            fenced = not fenced
        if not line.strip() and not fenced:
            if cur:
                out.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        out.append("\n".join(cur))
    return out


def is_self_talk(paragraph: str) -> bool:
    p = paragraph.strip()
    if not p or p.startswith("```") or _DIRECTIVE.search(p):
        return False
    return bool(_OPENERS.match(p) or _META.search(p))


def clean(text: str) -> str:
    """The reply with self-talk paragraphs removed (or unchanged if nothing,
    or everything, would go)."""
    if not text:
        return text
    paras = _paragraphs(text)
    kept = [p for p in paras if not is_self_talk(p)]
    if not kept or len(kept) == len(paras):
        return text
    return "\n\n".join(kept)
