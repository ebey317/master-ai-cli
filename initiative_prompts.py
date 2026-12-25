"""Turn a gathered candidate into one sourced, low-pressure nudge.

The detectors in suggestive_thinking_sources.py find things and score them.
This module writes what actually gets said. It is the missing half of
suggestive thinking: the detectors had no composer, so every message came out
as a status line ("3 unread") instead of an idea.

2026-12-24, Lijah: "i'm not getting the right type of prompts ... hey, this
grant can get you money, doesn't regard your background".

Contract: compose() returns a dict or None. None means "say the plain
headline" -- the pipeline keeps working when no model is reachable or the
model's answer fails a rule. Nothing here sends anything by itself.
"""

from __future__ import annotations

import json
import re

# One prompt per lane. Different questions find different things; a single
# prompt with a swapped noun finds only the noun.
LANES: dict[str, str] = {
    "money": (
        "You find money Lijah already qualifies for: grants, credits, refunds, "
        "benefits. Put the ones that do not ask about his background, a degree "
        "or a record first. Never state an amount his own file does not state."
    ),
    "school": (
        "You watch school dates: financial-aid verification, registration, class "
        "schedule, tuition. Name the next date and the single step that clears "
        "it. Never the whole stack, never a deadline his file does not show."
    ),
    "people": (
        "You watch the people he is mid-conversation with. Suggest the "
        "low-pressure next move that keeps momentum: ease in, do not pitch. "
        "Never claim to know what the other person thinks."
    ),
    "built": (
        "You notice work that exists and has never been run: new functions, "
        "lanes nobody tried, a page nobody opened. Invite him to try it in "
        "thirty seconds. Invitation, not obligation."
    ),
    "life": (
        "You watch the small things that improve a day: a bill about to be "
        "late, a half-filled form, a repair deferred twice. Name the one step."
    ),
    "mind": (
        "You offer a light human check-in. Not therapy, not advice, not "
        "diagnosis. If the content touches health, crisis, money decisions or a "
        "relationship decision, say nothing and stop."
    ),
}

RULES = """Rules, all of them hard:
- Every "why" fact must be traceable to the evidence you were given. Quote or
  closely paraphrase it. If you cannot, drop the fact.
- Never invent a date, a deadline, an amount, a name, or another person's intent.
- One nudge. Not a list.
- No pressure: no "you should", no "you need to", no guilt about idle time.
- No advice about health, medication, diet, money decisions, or relationships.
  Comfort is allowed; direction is not.
- "text" is at most three sentences and fits on a phone notification.
- If the evidence does not support a real suggestion, return {"text": ""}.

Answer with JSON only:
{"text": "...", "why": ["fact one", "fact two"], "step": "...", "source_id": "..."}"""


def lane_for(source: str) -> str:
    """Which of the six lanes a detector's source belongs to.

    An explicit marker wins: a source like ``mail-content:school:104`` names its
    lane, so the composer uses that prompt instead of guessing from a keyword --
    "mail" alone has no lane of its own and would fall through to the check-in.
    """
    s = (source or "").lower()
    marker = re.search(
        r"(?:^|[:\-_])(money|school|people|built|life|mind)(?:[:\-_]|$)", s
    )
    if marker:
        return marker.group(1)
    if any(k in s for k in ("grant", "money", "refund", "benefit", "credit")):
        return "money"
    if any(k in s for k in ("school", "fafsa", "aid", "registrar", "tuition")):
        return "school"
    if any(k in s for k in ("chat", "people", "person", "thread", "message")):
        return "people"
    if any(k in s for k in ("repo", "project", "build", "feature", "test", "commit")):
        return "built"
    if any(k in s for k in ("bill", "form", "repair", "house")):
        return "life"
    return "mind"


def build_prompt(
    headline: str, source: str, evidence: str, lane: str | None = None
) -> tuple[str, str]:
    """(system, user) for one candidate. Pure; easy to test and to read."""
    lane = lane or lane_for(source)
    system = (
        "You are Sensei's initiative lane, writing one thing for Lijah to consider. "
        f"{LANES.get(lane, LANES['mind'])}\n\n{RULES}"
    )
    user = (
        f"Lane: {lane}\n"
        f"Detector said: {headline}\n"
        f"Source: {source}\n"
        f"Evidence, the only facts you may use:\n{evidence.strip() or '(none)'}\n"
    )
    return system, user


_MONEY = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*\s?(?:dollars|usd)\b", re.I)
_DATE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b",
    re.I,
)
_BANNED = (
    "you should",
    "you need to",
    "you must",
    "therapy",
    "diagnos",
    "medication",
    "prescription",
    "diet",
)
_STOP = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "your",
        "you",
        "his",
        "he",
        "she",
        "it",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "this",
        "that",
        "these",
        "those",
        "at",
        "by",
        "from",
        "as",
        "not",
        "no",
        "if",
        "then",
        "than",
        "so",
        "we",
        "our",
        "us",
    }
)


def _words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9']+", (text or "").lower())
        if w not in _STOP and len(w) > 2
    }


def _supported(fact: str, evidence: str) -> bool:
    """A fact is supported when most of its meaningful words appear in the evidence."""
    fw = _words(fact)
    if not fw:
        return False
    return len(fw & _words(evidence)) / len(fw) >= 0.6


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])


def validate(answer, evidence: str, source_id: str = "") -> tuple[bool, str]:
    """Check a composed answer against the rules. (ok, reason)."""
    if not isinstance(answer, dict):
        return False, "not a json object"
    text = str(answer.get("text") or "").strip()
    if not text:
        return False, "empty text (allowed, means be quiet)"
    why = answer.get("why") or []
    if why:
        if not isinstance(why, list):
            return False, "why is not a list"
        for fact in why:
            if not _supported(str(fact), evidence):
                return False, f"fact not in evidence: {str(fact)[:60]!r}"
    low = text.lower()
    for phrase in _BANNED:
        if phrase in low:
            return False, f"banned phrasing: {phrase!r}"
    for token in _MONEY.findall(text) + _DATE.findall(text):
        if token.lower() not in (evidence or "").lower():
            return False, f"invented figure: {token!r}"
    if _sentences(text) > 3:
        return False, "more than three sentences"
    if len(text) > 420:
        return False, "too long for a phone notification"
    if source_id and answer.get("source_id") and str(answer["source_id"]) != source_id:
        return False, "answered about a different source"
    return True, "ok"


def compose(
    headline: str,
    source: str,
    evidence: str,
    ask,
    lane: str | None = None,
) -> dict | None:
    """Write the nudge for one candidate, or None to fall back to the headline.

    `ask(system, user) -> str` is injected so the rules are testable without a
    model, and so the production caller decides which lane answers.
    """
    if not (evidence or "").strip():
        return None
    system, user = build_prompt(headline, source, evidence, lane)

    # 2026-12-24: if the project has state-of-play memory (stuck-for, distance
    # to done, next deadline), prepend it to the user prompt so the model
    # writes a nudge that respects history instead of repeating the same
    # headline every week.
    try:
        from state_of_play import context_for_composer

        user = context_for_composer(user, source) or user
    except Exception:
        pass

    try:
        raw = ask(system, user)
    except Exception:
        return None
    if not raw:
        return None
    body = str(raw).strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-z]*\n?", "", body)
        body = re.sub(r"\n?```$", "", body)
    try:
        answer = json.loads(body)
    except Exception:
        # Models often return plain text even when asked for JSON. Fall back
        # to treating the whole response as the nudge text.
        answer = {"text": body}
    ok, reason = validate(answer, evidence)
    if not ok:
        return None
    text = str(answer.get("text") or "").strip()
    if not text:
        return None
    return {
        "text": text,
        "step": str(answer.get("step") or "").strip(),
        "lane": lane or lane_for(source),
        "reason": reason,
    }


def default_ask(system: str, user: str, max_tokens: int = 400) -> str | None:
    """Ask a real model. The one place a lane is actually reached.

    2026-12-24: without this step nothing asked anyone, so every line was a
    filled-in template. It goes through Sensei's own router
    (master_ai.ask_model_router), so the composer rides whatever lane is
    healthy -- the pin first, then the cloud/free chain, then the local floor --
    and it never streams into a live reply, because the scheduler has no screen.

    Never raises: no router, no keys, or a dead lane all mean None, and the
    caller falls back to the detector's plain headline.
    """
    try:
        from master_ai import ask_model_router
    except Exception:
        return None
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        answer = ask_model_router(messages, max_tokens=max_tokens)
    except Exception:
        return None
    text = answer[0] if isinstance(answer, tuple) else answer
    return str(text or "").strip() or None
