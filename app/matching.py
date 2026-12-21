"""Server-side scoring: 0.5 role fit + 0.3 tag overlap + 0.2 vector similarity."""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

from .bots import is_bot_phone

W_ROLE, W_TAGS, W_VECTOR = 0.5, 0.3, 0.2
# Someone "matches you" when their score clears this bar. Role fit in one
# direction alone (0.25) is enough; a vague vector resemblance is not.
MATCH_MIN_SCORE = 0.2

_STOP = {"a", "an", "the", "of", "and", "or", "at", "in", "for", "to", "with", "who", "people", "person", "someone"}


# Words for the same thing, so "ML engineer" fits someone who wants an "AI engineer".
_PHRASES = [
    (re.compile(r"\b(machine learning|artificial intelligence|deep learning|generative ai|gen ai)\b"), "ai"),
]
_SAME = {
    "ml": "ai", "llm": "ai", "genai": "ai", "dl": "ai", "nlp": "ai",
    "developer": "engineer", "dev": "engineer", "swe": "engineer", "programmer": "engineer",
    "coder": "engineer", "builder": "engineer",
}


def _tokens(text: str) -> set[str]:
    text = (text or "").lower()
    for pattern, word in _PHRASES:
        text = pattern.sub(word, text)
    words = re.findall(r"[a-z0-9+#]+", text)
    out = set()
    for w in words:
        if w in _STOP:
            continue
        if len(w) > 3 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(_SAME.get(w, w))
    return out


def role_matches(role: str, wanted: Iterable[str]) -> bool:
    """Does `role` satisfy any of the wanted roles? "ML engineer" satisfies "engineers"."""
    r = _tokens(role)
    if not r:
        return False
    for want in wanted or []:
        w = _tokens(want)
        if w and (w <= r or r <= w):
            return True
    return False


def role_fit(me: dict[str, Any], other: dict[str, Any]) -> float:
    """Both ways: 1.0 if each is who the other wants to meet, 0.5 if one way."""
    a = role_matches(other.get("role") or "", me.get("wants_roles") or [])
    b = role_matches(me.get("role") or "", other.get("wants_roles") or [])
    return (a + b) / 2


def wanted(me: dict[str, Any], other: dict[str, Any]) -> bool:
    """Is `other` the kind of person `me` said they want to meet?"""
    return role_matches(other.get("role") or "", me.get("wants_roles") or [])


def tag_overlap(a: Iterable[str], b: Iterable[str]) -> float:
    """Jaccard overlap of normalised tags."""
    sa = {" ".join(sorted(_tokens(t))) for t in a or []} - {""}
    sb = {" ".join(sorted(_tokens(t))) for t in b or []} - {""}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def score(me: dict[str, Any], other: dict[str, Any]) -> float:
    sim = max(0.0, min(1.0, float(other.get("similarity") or 0.0)))
    return round(
        W_ROLE * role_fit(me, other)
        + W_TAGS * tag_overlap(me.get("tags") or [], other.get("tags") or [])
        + W_VECTOR * sim,
        4,
    )


def rank(me: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score every candidate and return those that match, best first.

    Demo bots (match_everyone) always clear the bar. Real people come first,
    then demo attendees (+1-555 numbers), then demo bots, so demos only fill
    empty slots.
    """
    scored = []
    for c in candidates:
        s = score(me, c)
        if c.get("match_everyone"):
            s = max(s, MATCH_MIN_SCORE)
        scored.append({**c, "score": s})
    scored = [c for c in scored if c["score"] >= MATCH_MIN_SCORE]
    # Real people first, then demo attendees (+1-555), then match-everyone bots.
    # Within each, the people you asked to meet come first: who you want counts
    # more than who wants you (the score, and so who matches, stays symmetric).
    scored.sort(
        key=lambda c: (
            not c.get("match_everyone"), not is_bot_phone(c.get("phone")), wanted(me, c),
            c["score"], c.get("similarity") or 0,
        ),
        reverse=True,
    )
    return scored


def below_bar(me: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Real people at the event who don't clear the bar, best first.

    Shown only when nobody clears it, so you see who's there instead of
    "you're one of the first". Never used for heads-up texts.
    """
    scored = [{**c, "score": score(me, c)} for c in candidates if not c.get("match_everyone")]
    scored = [c for c in scored if c["score"] < MATCH_MIN_SCORE]
    scored.sort(key=lambda c: (c["score"], c.get("similarity") or 0), reverse=True)
    return scored


def real(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Matches that are real people, not demo bots."""
    return [m for m in matches if not m.get("match_everyone")]
