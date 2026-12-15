"""The conversation logic shared by the Linq webhook and the browser tester.

Steps, stored in people.step:
  event      -> waiting for the event (Luma link or name)
  role       -> waiting for what they do
  interests  -> waiting for their interests
  wants      -> waiting for who they want to meet tonight
  ready      -> profile built and has matches; YES / MATCHES sends their top 3
  waiting    -> profile built, nobody fits yet; texted when someone who fits joins

When someone finishes, everyone already finished at the same event who matches
them (score >= 0.2) gets a heads-up text, at most once per pair and at most
3 per person per hour.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .bots import is_bot_phone
from .events import parse_event
from .llm import LLM, profile_text
from .matching import rank
from .store import FINISHED_STEPS, NOTIFY_MAX_PER_HOUR, Store

log = logging.getLogger("kinnect.brain")

# deliver(phone, source, text): sends a text that isn't a direct reply.
Deliver = Callable[[str, str, str], Awaitable[None]]

# First message: no links (a link in a first text raises carrier flagging risk).
GREETING = "Hey! I'm Kinnect. Which event are you going to? Send the Luma link or the name."
ASK_EVENT_AGAIN = "Which event are you going to? Send the Luma link or the name."
ASK_ROLE = "Got it. What do you do?"
ASK_INTERESTS = "Nice. What are you into? A few interests is perfect."
ASK_WANTS = "Last one: who do you want to meet tonight?"
NUDGE = "Text MATCHES for your top 3, or RESET to start over."
FIRST_AT_EVENT = "You're one of the first at {event}! I'll text you as soon as someone who fits joins."
STILL_WAITING = "No one who fits at {event} yet. I'll text you as soon as someone does."
NOT_DONE = "Almost there. {question}"
HEADS_UP = "New match at {event}: {role}, {reason}. Reply MATCHES to see your list."

MAX_ANSWER = 500
CANDIDATE_LIMIT = 200
YES_WORDS = {
    "yes", "y", "yeah", "yea", "yep", "yup", "sure", "ok", "okay", "please",
    "top 3", "top3", "match", "go", "send", "send them", "show me",
}
QUESTIONS = {"event": ASK_EVENT_AGAIN, "role": ASK_ROLE, "interests": ASK_INTERESTS, "wants": ASK_WANTS}
NOTIFY_CONCURRENCY = 5


@dataclass
class Result:
    reply: str
    # Run after the reply has gone out: heads-up texts to existing matches.
    followup: Callable[[Deliver], Awaitable[None]] | None = None


def you_are_in(count: int, event: str) -> str:
    if count == 0:
        return FIRST_AT_EVENT.format(event=event)
    if count == 1:
        return f"You're in! 1 person at {event} matches you. Want your match?"
    top = "your top 3" if count >= 3 else f"your top {count}"
    return f"You're in! {count} people at {event} match you. Want {top}?"


ACRONYMS = {"ai", "ml", "vc", "ux", "ui", "pm", "ceo", "cto", "cfo", "coo", "cmo", "vp", "hr", "gtm", "qa", "llm"}


def display_role(role: str, phone: str | None = None) -> str:
    """Role as shown in texts. Demo bots get a "(demo)" tag so nobody mistakes
    one for a real person; the stored role and matching are unchanged."""
    words = [w.upper() if w.lower() in ACRONYMS else w for w in role.strip().split()]
    text = " ".join(words) or "Fellow attendee"
    text = text[:1].upper() + text[1:]
    return f"{text} (demo)" if is_bot_phone(phone) else text


def is_yes(text: str) -> bool:
    t = re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()
    return t in YES_WORDS or t.startswith("yes")


async def handle_message(store: Store, llm: LLM, phone: str, text: str, source: str) -> Result:
    """Record the inbound text, decide the reply, record it, and return it.

    The caller sends `reply`, then awaits `followup(deliver)` if there is one.
    """
    text = (text or "").strip()[:MAX_ANSWER]
    await store.log_turn(phone, "in", text, source)
    result = await _decide(store, llm, phone, text, source)
    if isinstance(result, str):
        result = Result(result)
    await store.log_turn(phone, "out", result.reply, source)
    return result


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


async def _decide(store: Store, llm: LLM, phone: str, text: str, source: str) -> str | Result:
    person = await store.get_person(phone)
    command = re.sub(r"[^a-z]", "", text.lower())

    # Any first text, and RESET at any time, starts the questionnaire.
    if person is None or command == "reset" or not person.get("step"):
        await store.upsert_person(_blank(phone, source))
        return GREETING

    step = person["step"]
    finished = step in FINISHED_STEPS

    if command == "matches":
        if finished:
            return await _top_three(store, llm, person)
        return NOT_DONE.format(question=QUESTIONS.get(step, ASK_EVENT_AGAIN))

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
        me = {**person, **profile}
        matches = await _ranked(store, me)
        if not matches:
            await store.upsert_person({"phone": phone, "step": "waiting"})
        reply = you_are_in(len(matches), me.get("event_label") or "your event")

        async def followup(deliver: Deliver) -> None:
            await notify_matches(store, llm, me, matches, deliver)

        return Result(reply, followup if matches else None)

    # Finished: "ready" or "waiting".
    if is_yes(text):
        return await _top_three(store, llm, person)
    return NUDGE


async def _ranked(store: Store, me: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = await store.match_people(me["id"], me["event_key"], CANDIDATE_LIMIT)
    return rank(me, candidates)


async def _top_three(store: Store, llm: LLM, me: dict[str, Any]) -> str:
    """Their current top 3, or however many exist."""
    event = me.get("event_label") or "your event"
    top = (await _ranked(store, me))[:3]
    if not top:
        return STILL_WAITING.format(event=event)
    if me.get("step") == "waiting":
        await store.upsert_person({"phone": me["phone"], "step": "ready"})
    lines = await llm.why_lines(me, top)
    out = [f"Your top {len(top)} at {event}:" if len(top) > 1 else f"Your match at {event}:"]
    for i, (m, why) in enumerate(zip(top, lines), start=1):
        out.append(f"{i}. {display_role(m.get('role') or '', m.get('phone'))}: {why}")
    return "\n".join(out)


def _reason_fragment(line: str) -> str:
    """'You both love climate.' -> 'you both love climate' (fits after a comma)."""
    line = line.strip().rstrip(".!?;: ")
    if len(line) > 1 and line[0].isupper() and line[1].islower():
        line = line[0].lower() + line[1:]
    return line


async def notify_matches(
    store: Store, llm: LLM, newcomer: dict[str, Any], matches: list[dict[str, Any]], deliver: Deliver
) -> int:
    """Text each existing match about the newcomer. Returns how many were sent.

    Scores are symmetric (role fit averages both directions; tag overlap and
    cosine similarity are symmetric), so the newcomer's matches are exactly the
    existing people who match the newcomer. match_people already limits them to
    finished profiles at the same event from the same source (sms or web).
    """
    event = newcomer.get("event_label") or "your event"
    source = newcomer.get("source") or "sms"
    gate = asyncio.Semaphore(NOTIFY_CONCURRENCY)

    async def one(other: dict[str, Any]) -> bool:
        async with gate:
            # Demo bots match like anyone else but are never texted.
            if is_bot_phone(other.get("phone")):
                return False
            # Claim first: the unique pair and the hourly cap are enforced atomically.
            if not await store.claim_notification(other["id"], newcomer["id"], NOTIFY_MAX_PER_HOUR):
                return False
            reason = (await llm.why_lines(other, [newcomer]))[0]
            text = HEADS_UP.format(
                event=event, role=display_role(newcomer.get("role") or "", newcomer.get("phone")), reason=_reason_fragment(reason)
            )
            if other.get("step") == "waiting":
                await store.upsert_person({"phone": other["phone"], "step": "ready"})
            await store.log_turn(other["phone"], "out", text, source)
            try:
                await deliver(other["phone"], source, text)
            except Exception:
                log.exception("heads-up delivery failed")
                return False
            return True

    results = await asyncio.gather(*(one(m) for m in matches), return_exceptions=True)
    for r in results:
        if isinstance(r, Exception):
            log.error("heads-up failed: %s", type(r).__name__)
    return sum(r is True for r in results)
