"""Club different spellings and links of the same event into one event key.

1. Known aliases (EVENT_ALIASES here, and the event_aliases table in
   supabase/schema.sql): "Merry Shipma", "merryshipmas" and the Luma link
   luma.com/9t2p2jjs are all "Merry Shipmas".
2. Typos of events people already joined: a typed name is compared with the
   names other people used. Near-certain matches merge on their own; plausible
   ones ("Merry Shipmas NYC", "Shipmas") are offered back as a question:
   "Did you mean Merry Shipmas? Reply YES, or NO to keep ...".
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .events import parse_event

log = logging.getLogger("kinnect.events")

MERRY_SHIPMAS = ("name:merryshipmas", "Merry Shipmas")

# alias key -> (event key, label). Keep in sync with event_aliases in supabase/schema.sql.
EVENT_ALIASES: dict[str, tuple[str, str]] = {
    "name:merryshipmas": MERRY_SHIPMAS,
    "name:merryshipma": MERRY_SHIPMAS,
    "name:merryshipmass": MERRY_SHIPMAS,
    "name:meryshipmas": MERRY_SHIPMAS,
    "luma:9t2p2jjs": MERRY_SHIPMAS,
}

# A typed name that contains one of these words is that event, whatever else is
# around it: "Merry Shipmas NYC", "Shipmas 2026", "the merry shipmas party".
EVENT_WORDS: dict[str, tuple[str, str]] = {
    "shipmas": MERRY_SHIPMAS,
}

# The event Kinnect suggests to people who don't know what to type.
FEATURED_EVENT = os.getenv("FEATURED_EVENT", "").strip() or "Merry Shipmas"

_UNSURE_WHOLE = {"idk", "dunno", "not sure", "unsure", "no idea", "none", "nothing", "no", "nope", "help",
                 "i dont know", "dont know", "i don't know", "don't know", "which one", "what event"}
_UNSURE_PART = re.compile(r"\b(idk|not sure|no idea|i don'?t know|dunno)\b", re.IGNORECASE)


def is_unsure(text: str) -> bool:
    """"idk", "not sure", "?", "idk, a hackathon?": they don't know what to type.
    Short words ("no", "none") only count as the whole answer, so "No Code Summit" is an event."""
    t = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", text.lower())).strip()
    return not t or t in _UNSURE_WHOLE or bool(_UNSURE_PART.search(text))


def featured_event() -> tuple[str, str]:
    """(event_key, label) of FEATURED_EVENT, after aliases."""
    parsed = parse_event(FEATURED_EVENT)
    key, label = (parsed[0], parsed[1]) if parsed else ("name:merryshipmas", "Merry Shipmas")
    return EVENT_ALIASES.get(key, (key, label))


SAME = 0.9  # at or above: same event, merged without asking
MAYBE = 0.75  # at or above: ask "Did you mean ...?"
MIN_FUZZY_LEN = 5  # shorter names are too ambiguous to guess at


@dataclass
class EventChoice:
    key: str
    label: str
    link: str | None
    typed_label: str
    # Set when we're not sure: the event they probably meant.
    suggest_key: str | None = None
    suggest_label: str | None = None


def _known_map(rows: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """match_key -> (event_key, label); aliases win over what people typed."""
    known: dict[str, tuple[str, str]] = {}
    for r in rows:
        if r.get("match_key") and r.get("event_key"):
            known.setdefault(r["match_key"], (r["event_key"], r.get("event_label") or r["event_key"]))
    for alias, target in EVENT_ALIASES.items():
        known[alias] = target
    return known


def _similarity(a: str, b: str) -> float:
    ratio = SequenceMatcher(None, a, b).ratio()
    shorter, longer = sorted((a, b), key=len)
    if len(shorter) >= MIN_FUZZY_LEN and shorter in longer:
        ratio = max(ratio, MAYBE)  # "Shipmas" / "Merry Shipmas NYC": worth asking
    return ratio


async def resolve_event(store: Any, text: str) -> EventChoice | None:
    """Turn an answer to "Which event?" into an event, or None if it's unusable."""
    parsed = parse_event(text)
    if not parsed:
        return None
    key, label, link = parsed
    try:
        rows = await store.known_events()
    except Exception:  # schema.sql not re-run yet: built-in aliases still work
        log.exception("known_events failed; using built-in aliases only")
        rows = []
    known = _known_map(rows)

    if key in known:
        event_key, event_label = known[key]
        return EventChoice(event_key, event_label, link, label)
    if key.startswith("name:"):
        for word, (event_key, event_label) in EVENT_WORDS.items():
            if word in key[5:]:
                return EventChoice(event_key, event_label, link, label)
    if not key.startswith("name:") or len(key) - 5 < MIN_FUZZY_LEN:
        return EventChoice(key, label, link, label)

    body = key[5:]
    best: tuple[float, str, str] | None = None
    for match_key, (event_key, event_label) in known.items():
        if not match_key.startswith("name:") or event_key == key:
            continue
        score = _similarity(body, match_key[5:])
        if best is None or score > best[0]:
            best = (score, event_key, event_label)
    if best and best[0] >= SAME:
        return EventChoice(best[1], best[2], link, label)
    if best and best[0] >= MAYBE:
        return EventChoice(key, label, link, label, suggest_key=best[1], suggest_label=best[2])
    return EventChoice(key, label, link, label)


async def label_for(store: Any, event_key: str) -> str | None:
    try:
        rows = await store.known_events()
    except Exception:
        rows = []
    for k, (event_key_, label) in _known_map(rows).items():
        if event_key_ == event_key:
            return label
    return None
