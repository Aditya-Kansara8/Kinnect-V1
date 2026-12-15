"""The conversation logic shared by the Linq webhook and the browser tester.

Steps, stored in people.step:
  event      -> waiting for the event (Luma link or name)
  role       -> waiting for what they do
  interests  -> waiting for their interests
  wants      -> waiting for who they want to meet tonight
  ready      -> profile built; YES sends their top 3
"""

from __future__ import annotations

import re
from typing import Any

from .events import parse_event
from .llm import LLM, profile_text
from .matching import rank
from .store import Store

# First message: no links (a link in a first text raises carrier flagging risk).
GREETING = "Hey! I'm Kinnect. Which event are you going to? Send the Luma link or the name."
ASK_EVENT_AGAIN = "Which event are you going to? Send the Luma link or the name."
ASK_ROLE = "Got it. What do you do?"
ASK_INTERESTS = "Nice. What are you into? A few interests is perfect."
ASK_WANTS = "Last one: who do you want to meet tonight?"
NUDGE = "Text YES for your top 3 matches, or RESET to start over."
NO_MATCHES = "No matches at {event} yet. Text YES later and I'll check again."

MAX_ANSWER = 500
CANDIDATE_LIMIT = 200
YES_WORDS = {
    "yes", "y", "yeah", "yea", "yep", "yup", "sure", "ok", "okay", "please",
    "top 3", "top3", "matches", "match", "go", "send", "send them", "show me",
}


def you_are_in(count: int, event: str) -> str:
    if count == 0:
        return f"You're in! No one at {event} matches you yet. Text YES later and I'll check again."
    if count == 1:
        return f"You're in! 1 person at {event} matches you. Want your match?"
    top = "your top 3" if count >= 3 else f"your top {count}"
    return f"You're in! {count} people at {event} match you. Want {top}?"


ACRONYMS = {"ai", "ml", "vc", "ux", "ui", "pm", "ceo", "cto", "cfo", "coo", "cmo", "vp", "hr", "gtm", "qa", "llm"}


def display_role(role: str) -> str:
    words = [w.upper() if w.lower() in ACRONYMS else w for w in role.strip().split()]
    text = " ".join(words) or "Fellow attendee"
    return text[:1].upper() + text[1:]


def is_yes(text: str) -> bool:
    t = re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()
    return t in YES_WORDS or t.startswith("yes")


async def handle_message(store: Store, llm: LLM, phone: str, text: str, source: str) -> str:
    """Record the inbound text, decide the reply, record it, and return it."""
    text = (text or "").strip()[:MAX_ANSWER]
    await store.log_turn(phone, "in", text, source)
    reply = await _decide(store, llm, phone, text, source)
    await store.log_turn(phone, "out", reply, source)
    return reply


def _blank(phone: str, source: str) -> dict[str, Any]:
    return {
        "phone": phone,
        "source": source,
        "step": "event",
        "event_key": None,
        "event_label": None,
        "event_link": None,
        "what_they_do": None,
        "interests_raw": None,
        "wants_raw": None,
        "role": None,
        "tags": [],
        "wants_roles": [],
        "profile_text": None,
        "embedding": None,
    }


async def _decide(store: Store, llm: LLM, phone: str, text: str, source: str) -> str:
    person = await store.get_person(phone)
    command = re.sub(r"[^a-z]", "", text.lower())

    # Any first text, and RESET at any time, starts the questionnaire.
    if person is None or command == "reset" or not person.get("step"):
        await store.upsert_person(_blank(phone, source))
        return GREETING

    step = person["step"]

    if step == "event":
        event = parse_event(text)
        if not event:
            return ASK_EVENT_AGAIN
        key, label, link = event
        await store.upsert_person(
            {"phone": phone, "event_key": key, "event_label": label, "event_link": link, "step": "role"}
        )
        return ASK_ROLE

    if not text:
        return {"role": ASK_ROLE, "interests": ASK_INTERESTS, "wants": ASK_WANTS}.get(step, NUDGE)

    if step == "role":
        await store.upsert_person({"phone": phone, "what_they_do": text, "step": "interests"})
        return ASK_INTERESTS

    if step == "interests":
        await store.upsert_person({"phone": phone, "interests_raw": text, "step": "wants"})
        return ASK_WANTS

    if step == "wants":
        person = {**person, "wants_raw": text}
        profile = await llm.extract_profile(
            {
                "event": person.get("event_label") or "",
                "what_they_do": person.get("what_they_do") or "",
                "interests": person.get("interests_raw") or "",
                "wants": text,
            }
        )
        summary = profile_text(profile)
        embedding = await llm.embed(summary)
        await store.upsert_person(
            {
                "phone": phone,
                "wants_raw": text,
                **profile,
                "profile_text": summary,
                "embedding": embedding,
                "step": "ready",
            }
        )
        matches = await _ranked(store, {**person, **profile})
        return you_are_in(len(matches), person.get("event_label") or "your event")

    # step == "ready"
    if is_yes(text):
        return await _top_three(store, llm, person)
    return NUDGE


async def _ranked(store: Store, me: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = await store.match_people(me["id"], me["event_key"], CANDIDATE_LIMIT)
    return rank(me, candidates)


async def _top_three(store: Store, llm: LLM, me: dict[str, Any]) -> str:
    event = me.get("event_label") or "your event"
    top = (await _ranked(store, me))[:3]
    if not top:
        return NO_MATCHES.format(event=event)
    lines = await llm.why_lines(me, top)
    out = [f"Your top {len(top)} at {event}:" if len(top) > 1 else f"Your match at {event}:"]
    for i, (m, why) in enumerate(zip(top, lines), start=1):
        out.append(f"{i}. {display_role(m.get('role') or '')}: {why}")
    return "\n".join(out)
