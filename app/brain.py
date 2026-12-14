"""The conversation logic shared by the Linq webhook and the browser tester."""

from __future__ import annotations

import re

from .store import Store

WELCOME = "Welcome to Kinnect. Send the event link and one line about you."
JOINED = "You're in. I'll text your top 3 matches once more people join."
NEED_START = "Text START to join Kinnect."
NEED_LINK = "I need the event link too. Send the event link and one line about you."
NEED_INTRO = "Got the link. Now send it again with one line about you."

LINK_RE = re.compile(
    r"(https?://[^\s<>\"]+|www\.[^\s<>\"]+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/[^\s<>\"]*)",
    re.IGNORECASE,
)


def split_link_and_intro(text: str) -> tuple[str | None, str]:
    """Pull the first link out of a message; the rest is the intro."""
    match = LINK_RE.search(text)
    if not match:
        return None, text.strip()
    link = match.group(1).rstrip(".,;:!?)]}")
    if not link.lower().startswith(("http://", "https://")):
        link = "https://" + link
    intro = (text[: match.start()] + " " + text[match.end():]).strip()
    intro = re.sub(r"\s+", " ", intro).strip(" -–—:,")
    return link, intro


async def handle_message(store: Store, phone: str, text: str, source: str) -> str:
    """Record the inbound text, decide the reply, record it, and return it."""
    text = (text or "").strip()
    await store.log_turn(phone, "in", text, source)
    reply = await _decide(store, phone, text, source)
    await store.log_turn(phone, "out", reply, source)
    return reply


async def _decide(store: Store, phone: str, text: str, source: str) -> str:
    if text.upper().strip(" .!") == "START":
        await store.upsert_person({"phone": phone, "status": "awaiting_intro", "source": source})
        return WELCOME

    person = await store.get_person(phone)
    if not person:
        return NEED_START
    if person.get("status") == "joined":
        return JOINED

    link, intro = split_link_and_intro(text)
    if not link:
        return NEED_LINK
    if not intro:
        return NEED_INTRO
    await store.upsert_person(
        {
            "phone": phone,
            "event_link": link,
            "intro": intro,
            "status": "joined",
            "source": source,
        }
    )
    return JOINED
