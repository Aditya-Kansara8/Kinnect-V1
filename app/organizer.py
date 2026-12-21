"""Organizer view: counts for one event. Numbers only, never names or contacts.

Attendees are finished, real profiles at the event (demo profiles and demo bots
are counted separately). A match is a pair of attendees where either one clears
the same bar the match list uses (role fit, shared interests, profile similarity).
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations
from typing import Any

from .bots import is_bot_phone, is_sample_id
from .matching import MATCH_MIN_SCORE, cosine, score
from .people import display_role

TOP = 8
MIN_SHOWN = 2  # an interest or role used by just one person isn't listed


def _pair_matches(a: dict[str, Any], b: dict[str, Any]) -> bool:
    sim = cosine(a.get("embedding"), b.get("embedding"))
    return max(score(a, {**b, "similarity": sim}), score(b, {**a, "similarity": sim})) >= MATCH_MIN_SCORE


def stats(rows: list[dict[str, Any]], event_label: str) -> dict[str, Any]:
    people = [r for r in rows if not is_bot_phone(r.get("phone")) and not is_sample_id(r.get("phone"))
              and not r.get("match_everyone")]
    demos = len(rows) - len(people)
    matched: set[str] = set()
    pairs = 0
    for a, b in combinations(people, 2):
        if _pair_matches(a, b):
            pairs += 1
            matched.update((a["id"], b["id"]))
    tags = Counter(t.strip().lower() for p in people for t in set(p.get("tags") or []) if t and t.strip())
    roles = Counter(display_role(p.get("role") or "") for p in people if p.get("role"))
    n = len(people)
    return {
        "event": event_label,
        "attendees": n,
        "texted": sum(1 for p in people if p.get("source") == "sms"),
        "browser": sum(1 for p in people if p.get("source") == "web"),
        "demo_profiles": demos,
        "matches": pairs,
        "matched_people": len(matched),
        "matched_share": round(100 * len(matched) / n) if n else 0,
        "per_person": round(2 * pairs / n, 1) if n else 0,
        "interests": [{"name": k, "count": v} for k, v in tags.most_common(TOP) if v >= MIN_SHOWN],
        "roles": [{"name": k, "count": v} for k, v in roles.most_common(TOP) if v >= MIN_SHOWN],
    }
