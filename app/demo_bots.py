"""Three demo bots (Bot1, Bot2, Bot3) that match every profile, at every event.

They give first-timers an example of the payoff ("text MATCHES to see what a
match looks like") and appear under "Bots for demo" after the real people in anyone's list. They are:
  - always tagged "(demo)" when shown (see app/people.py),
  - listed after real people at the event,
  - never counted in "X people at <event> match you",
  - never texted (+1-555 numbers, see app/bots.py).

Seeded on startup when missing (set DEMO_BOTS=0 to turn them off). Profiles are
built exactly like a real signup: the same LLM extraction and embedding.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from .llm import LLM
from .store import Store

log = logging.getLogger("kinnect.demo_bots")

DEMO_BOTS: list[dict[str, str]] = [
    {
        "phone": "+1-555-0200",
        "name": "Bot1",
        "title": "ML Engineer",
        "company": "Ledgerly",
        "interests": "RAG, AI agents, evals, open source, chess",
        "wants": "founders, designers, engineers",
    },
    {
        "phone": "+1-555-0201",
        "name": "Bot2",
        "title": "Founder",
        "company": "Tabletalk",
        "interests": "voice AI, startups, community, product, coffee",
        "wants": "engineers, investors, designers",
    },
    {
        "phone": "+1-555-0202",
        "name": "Bot3",
        "title": "Product Designer",
        "company": "Northlight Studio",
        "interests": "design systems, developer experience, UX research, photography",
        "wants": "founders, engineers, product managers",
    },
]


def demo_bots_enabled() -> bool:
    return os.getenv("DEMO_BOTS", "1").strip().lower() not in {"0", "false", "no", "off"}


async def seed_demo_bots(store: Store, llm: LLM) -> int:
    """Create any missing demo bot. Returns how many were added."""
    from .brain import _build_profile  # same profile building as a real signup

    added = 0
    for bot in DEMO_BOTS:
        existing = await store.get_person(bot["phone"])
        if existing and existing.get("match_everyone"):
            # Already there (e.g. inserted by schema.sql, which can't embed):
            # refresh the embedding when an LLM is configured.
            if getattr(llm, "client", None) and existing.get("profile_text"):
                vec = await llm.embed(existing["profile_text"])
                if vec is not None:
                    await store.upsert_person({"phone": bot["phone"], "embedding": vec})
            continue
        person: dict[str, Any] = {
            "phone": bot["phone"],
            "name": bot["name"],
            "title": bot["title"],
            "company": bot["company"],
            "what_they_do": f"{bot['title']} at {bot['company']}",
            "interests_raw": bot["interests"],
            "wants_raw": bot["wants"],
            "event_label": "any event",
        }
        fields = await _build_profile(llm, person)
        await store.upsert_person(
            {
                **{k: v for k, v in person.items() if k != "event_label"},
                **fields,
                "source": "sms",
                "step": "ready",
                "event_key": None,
                "event_label": None,
                "match_everyone": True,
            }
        )
        added += 1
    if added:
        log.info("Seeded %d demo bots", added)
    return added
