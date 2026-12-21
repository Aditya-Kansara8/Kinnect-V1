"""The conversation logic shared by the Linq webhook and the browser tester.

Steps, stored in people.step:
  event      -> waiting for the event (Luma link or name)
  event_confirm -> asked "Did you mean <event>?" (people.asking holds its key)
  name       -> waiting for their name
  title      -> waiting for their current title
  company    -> waiting for their company
  linkedin   -> waiting for their LinkedIn link (optional: SKIP)
  interests  -> waiting for their interests
  wants      -> waiting for who they want to meet tonight
  ready      -> profile built and has matches; YES / MATCHES sends their match list
  waiting    -> profile built, nobody fits yet; texted when someone who fits joins

When someone finishes, everyone already finished at the same event who matches
them (score >= 0.2) gets a heads-up text, at most once per pair and at most
3 per person per hour.

People who finished before names existed are asked for name, title and company
the next time they text (people.asking tracks which one), then their profile is
rebuilt. They stay matchable meanwhile. A legacy "role" step jumps to "name".
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from . import followups
from .bots import is_bot_phone, is_sample_id
from .config import DEFAULT_PUBLIC_URL
from .event_match import FEATURED_EVENT, featured_event, is_unsure, label_for, resolve_event
from .followups import is_demo, is_skip, parse_linkedin
from .followups import match_copy as _match_copy  # noqa: F401 (tests use brain._match_copy)
from .llm import LLM, answered_by, profile_text, stop_tracking, track_model_calls
from .matching import below_bar, rank, real
from .people import ACRONYMS, clean_company, clean_name, clean_title, describe, display_role, first_name  # noqa: F401
from .store import FINISHED_STEPS, NOTIFY_MAX_PER_HOUR, Store

log = logging.getLogger("kinnect.brain")

# deliver(phone, source, text): sends a text that isn't a direct reply.
Deliver = Callable[[str, str, str], Awaitable[None]]

# First message: no links (a link in a first text raises carrier flagging risk).
GREETING = (
    "Hey! I'm Kinnect. I find the people at your in-person event you'll click with, and what you already share, "
    "so saying hi is easy. It's 7 quick questions, then I'll show you who to meet and how to start the chat. "
    f"First: which event are you going to? Send the Luma link or the name, like {FEATURED_EVENT}."
)
ASK_EVENT_AGAIN = f"Which event are you going to? Send the Luma link or the name, like {FEATURED_EVENT}."
UNSURE_EVENT = "No problem. Kinnect is running at {event} tonight. Is that yours? Reply YES, or send your event's name or Luma link."
ASK_NAME = "Got it. What's your name?"
ASK_NAME_FOR = "Got it: {event}. What's your name?"
DID_YOU_MEAN = (
    "Did you mean {suggested}? Which event are you at?\n"
    "1. {suggested}\n"
    "2. {typed} (a separate event)\n"
    "Reply 1 or 2."
)
CONFIRMED = "Great, {event}. What's your name?"
KEPT = "OK, {event}. What's your name?"
ASK_TITLE = "Nice to meet you, {first}! What's your current title?"
ASK_TITLE_PLAIN = "What's your current title?"
ASK_COMPANY = "And which company are you at?"
ASK_NAME_AGAIN = "Sorry, what's your name?"
UPDATE_NAME = "Quick update: Kinnect now shows names. What's your name?"
UPDATE_DONE = "Thanks, you're all set. Text MATCHES for your list."
ASK_LINKEDIN = (
    "Thanks! What's your LinkedIn link? It's only shared with a match if you say yes to their request. "
    "Reply SKIP to skip."
)
ASK_LINKEDIN_AGAIN = "That doesn't look like a LinkedIn profile link (linkedin.com/in/...). Send it again, or SKIP."
ASK_INTERESTS = "What are you into? A few interests is perfect."
ASK_WANTS = "Last one: who do you want to meet tonight?"
NUDGE = "Text MATCHES for your list, EDIT to change an answer, or RESET to start over."
FIRST_AT_EVENT = "You're one of the first at {event}! I'll text you as soon as someone who fits joins."
STILL_WAITING = "No one who fits at {event} yet. I'll text you as soon as someone does."
# Browser testers have no phone to text, so they're told to check back instead.
FIRST_AT_EVENT_WEB = "You're one of the first at {event}! Text MATCHES later to see who's joined."
STILL_WAITING_WEB = "No one who fits at {event} yet. Check back with MATCHES as more people join."
DEMO_OFFER = " Want to see 3 demo matches meanwhile? Reply YES."
YOU_ARE_IN_LIST = "You're in!"
# Says how the list is ordered, so the order feels earned.
RANKED_HEADER = "Your matches at {event}, ranked by who you asked to meet, then shared interests:"
# Strong fits are exactly who you asked to meet; loose fits share an interest.
NO_EXACT_FIT = (
    "You're in! Nobody at {event} is exactly who you asked to meet yet, but {who} an interest with you. "
    "Want to see them? Reply YES."
)
NO_EXACT_HEADER = "Nobody at {event} is exactly who you asked to meet yet, but these people share an interest with you:"
LOOSE_OFFER = (
    "Want loose fits too? {who} not exactly who you asked for, but {share} an interest with you. Reply MORE."
)
LOOSE_HEADER = "Loose fits at {event}: not exactly who you asked for, but you share an interest:"
# The first list stops at 3 people so it reads as a shortlist; MORE shows the rest.
SHOWN_FIRST = 3
MORE_OFFER = "Want more? {more}. Reply MORE."
MORE_HEADER = "More at {event}:"
NO_LOOSE = "That's everyone who fits at {event} for now. Text MATCHES for your list."
NO_STRONG_FIT = "You're in! No strong fit at {event} yet, but {others} here. Want to see who? Reply YES."
WEAK_HEADER = "No strong fit at {event} yet, but here's who's there:"
DEMO_HEADER = "No one at {event} yet, so here are {n} demo matches to show how it works:"
DEMO_HEADER_ONE = "No one at {event} yet, so here's a demo match to show how it works:"
# How you actually meet them: shown under every match list.
HOW_TO_MEET = (
    "How to meet: they're at {event} too. Find them in the room by name and use your \"Open with\" line, "
    "no awkward small talk. Kinnect never shares numbers, so this happens in person."
)
DEMO_NOTE = "These are demo profiles to show how it works. Real people at {event} will show up here as they join."
BOTS_HEADER = "Bots for demo:"
OPEN_WITH = '   Open with: "{opener}"'
DASHBOARD_LINE = "Your dashboard, to note who you met and ask for LinkedIns: {url}"
FOLLOW_UP_HELP = "After you meet someone, text MET 1: what you talked about. To ask for their LinkedIn, text LINKEDIN 1."
DASHBOARD_REPLY = "Your dashboard, to note who you met and ask for LinkedIns: {url}"
NOT_READY = "Notes and LinkedIn requests aren't switched on yet. Text MATCHES for your list meanwhile."
NO_DASHBOARD = "Your dashboard isn't ready yet. Text MATCHES for your list meanwhile."
WHO_IS_THAT = 'I couldn\'t find "{ref}" in your list. Use the number or first name from MATCHES, like MET 1 or LINKEDIN Priya.'
MET_HELP = "Text MET followed by their number or first name and what you talked about, like MET 1: we talked about evals."
LINKEDIN_HELP = "Text LINKEDIN 1 to ask match 1 for their LinkedIn, or LINKEDIN followed by your own link to save it."
LINKEDIN_SAVED = "Saved your LinkedIn. It's only shared when you say yes to someone's request."
MEMO_SAVED = "Saved: you met {first}.\n{summary}\nLinkedIn note, ready to paste:\n{note}"
MEMO_ASK = "\nText LINKEDIN {ref} to ask for their LinkedIn."
MEMO_DEMO = "\n(Demo profile: this shows how notes work.)"
NOT_DONE = "Almost there. {question}"
EDIT_MENU = "Your profile:\n{fields}\nReply with a number to change it, or DONE to keep it."
EDIT_FIELDS = (
    ("event", "Event"), ("name", "Name"), ("title", "Title"), ("company", "Company"),
    ("linkedin", "LinkedIn"), ("interests", "Interests"), ("wants", "Who you want to meet"),
)
EDIT_WORDS = {
    "event": "event", "name": "name", "title": "title", "role": "title", "job": "title",
    "company": "company", "linkedin": "linkedin", "interests": "interests", "interest": "interests",
    "wants": "wants", "meet": "wants", "who": "wants",
}
EDIT_ASK = {
    "event": "Which event are you at? Send the Luma link or the name.",
    "name": "What's your name?",
    "title": ASK_TITLE_PLAIN,
    "company": ASK_COMPANY,
    "linkedin": "What's your LinkedIn link? Reply SKIP to remove it.",
    "interests": "What are you into? A few interests is perfect.",
    "wants": "Who do you want to meet?",
}
EDIT_SAVED = "Updated your {field}. Text MATCHES for your refreshed list, or EDIT to change something else."
EDIT_KEPT = "No changes. Text MATCHES for your list."
EDIT_WHICH = "Reply with a number from 1 to 7, or DONE to keep your profile."
EDIT_FINISH_FIRST = "You can change answers once you're done. To fix your last answer, text BACK. {question}"
BACK_FIRST = "This is the first question. {question}"
BACK_TO = "OK, back one. {question}"
BACK_DONE = "You're all set. To change an answer, text EDIT."
BACK_WORDS = {"back", "goback", "undo", "previous"}
HEADS_UP = "New match at {event}: {who}, {reason}. Reply MATCHES to see your list."

MAX_ANSWER = 500
CANDIDATE_LIMIT = 200
YES_WORDS = {
    "yes", "y", "yeah", "yea", "yep", "yup", "sure", "ok", "okay", "please",
    "top 3", "top3", "match", "go", "send", "send them", "show me", "list", "the list", "see them",
}
QUESTIONS = {
    "event": ASK_EVENT_AGAIN,
    "event_confirm": "Reply YES or NO.",
    "name": "What's your name?",
    "title": ASK_TITLE_PLAIN,
    "company": ASK_COMPANY,
    "linkedin": ASK_LINKEDIN,
    "interests": ASK_INTERESTS,
    "wants": ASK_WANTS,
}
NOTIFY_CONCURRENCY = 5


@dataclass
class Result:
    reply: str
    # Run after the reply has gone out: heads-up texts to existing matches.
    followup: Callable[[Deliver], Awaitable[None]] | None = None
    # What to write to the turns log instead of the real text (names are redacted).
    log_inbound: str | None = None
    log_reply: str | None = None
    # The model that answered this turn and how long its calls took, if one was called.
    model: str | None = None
    latency_ms: int | None = None


def you_are_in(
    count: int, event: str, demo: bool = False, others: int = 0, demo_people: int = 0, web: bool = False
) -> str:
    """`count` is everyone who matches except the match-everyone bots; `demo_people`
    of them are demo profiles (+1-555), which aren't counted as people.
    `others`: real people at the event who don't clear the bar.
    `demo`: match-everyone bots are around to show examples."""
    humans = count - demo_people
    if count and not humans and others:
        # Demo profiles clear the bar but no real person does: lead with the
        # real people, the same way the MATCHES list does.
        who = "1 other person is" if others == 1 else f"{others} others are"
        return f"You're in! No strong fit at {event} yet, but {who} here, plus demo profiles. Want to see who? Reply YES."
    if count and not humans:
        what = "1 demo profile fits" if count == 1 else f"{count} demo profiles fit"
        return f"You're in! {what} you at {event}, and real people will show up as they join. Want to see them?"
    if humans and demo_people:
        people = "1 person" if humans == 1 else f"{humans} people"
        verb = "matches" if humans == 1 else "match"
        return f"You're in! {people} at {event} {verb} you, plus demo profiles. Want the list?"
    if count == 0 and others:
        who = "1 other person is" if others == 1 else f"{others} others are"
        return NO_STRONG_FIT.format(event=event, others=who)
    if count == 0:
        return (FIRST_AT_EVENT_WEB if web else FIRST_AT_EVENT).format(event=event) + (DEMO_OFFER if demo else "")
    if count == 1:
        ask = "Want the list?" if demo else "Want your match?"
        return f"You're in! 1 person at {event} matches you. {ask}"
    return f"You're in! {count} people at {event} match you. Want the list?"


NO_WORDS = {"no", "n", "nope", "nah", "keep", "keepit", "nokeepit", "notquite"}


def _plain(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


# Greetings and commands are never event names: "START" at the event question
# would otherwise become an event called START.
NOT_EVENTS = {
    "start", "restart", "hi", "hii", "hello", "hey", "heyy", "yo", "sup", "hola", "help", "menu",
    "matches", "match", "more", "dashboard", "edit", "back", "skip", "yes", "no", "ok", "okay", "test", "stop",
}


async def _choose_event(store: Store, phone: str, text: str) -> str:
    if re.sub(r"[^a-z]", "", text.lower()) in NOT_EVENTS:
        return GREETING
    if is_unsure(text):
        # New users often don't know what to type: suggest the event Kinnect is running at.
        key, label = featured_event()
        await store.upsert_person(
            {"phone": phone, "event_key": None, "event_label": None, "event_link": None,
             "asking": key, "step": "event_confirm"}
        )
        return UNSURE_EVENT.format(event=label)
    choice = await resolve_event(store, text)
    if not choice:
        return ASK_EVENT_AGAIN
    row = {"phone": phone, "event_key": choice.key, "event_label": choice.label, "event_link": choice.link}
    if choice.suggest_key:
        await store.upsert_person({**row, "asking": choice.suggest_key, "step": "event_confirm"})
        return DID_YOU_MEAN.format(suggested=choice.suggest_label, typed=choice.typed_label)
    await store.upsert_person({**row, "asking": None, "step": "name"})
    if choice.label.lower() != choice.typed_label.lower():
        return ASK_NAME_FOR.format(event=choice.label)
    return ASK_NAME


def source_of(phone: str | None) -> str:
    """Browser-test sessions are "web-..."; everything else came in by text."""
    return "web" if (phone or "").startswith("web-") else "sms"


def is_yes(text: str) -> bool:
    t = re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()
    return t in YES_WORDS or t.startswith("yes")


async def handle_message(store: Store, llm: LLM, phone: str, text: str, source: str) -> Result:
    """Record the inbound text, decide the reply, record it, and return it.

    The caller sends `reply`, then awaits `followup(deliver)` if there is one.
    """
    text = (text or "").strip()[:MAX_ANSWER]
    calls, token = track_model_calls()
    try:
        result = await _decide(store, llm, phone, text, source)
    finally:
        stop_tracking(token)
    if isinstance(result, str):
        result = Result(result)
    result.model, result.latency_ms = answered_by(calls)
    inbound = text if result.log_inbound is None else result.log_inbound
    await store.log_turn(phone, "in", inbound, source)
    await store.log_turn(phone, "out", result.reply if result.log_reply is None else result.log_reply, source)
    return result


def _blank(phone: str, source: str) -> dict[str, Any]:
    return {
        "phone": phone,
        "source": source,
        "step": "event",
        "event_key": None,
        "event_label": None,
        "event_link": None,
        "name": None,
        "title": None,
        "company": None,
        "linkedin": None,
        "asking": None,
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
        if person and person.get("id") and command == "reset":
            try:  # a fresh start: old met notes and LinkedIn asks go too
                await store.clear_history(person["id"])
            except Exception as exc:
                log.warning("reset: history not cleared: %s", type(exc).__name__)
        await store.upsert_person(_blank(phone, source))
        return GREETING

    step = person["step"]
    finished = step in FINISHED_STEPS
    first_word = (text.lower().split() or [""])[0]

    # Change an answer: BACK while answering, EDIT once done.
    if command in BACK_WORDS:
        return BACK_DONE if finished else await _go_back(store, person)
    editing = str(person.get("asking") or "").startswith("edit")
    if finished and not is_bot_phone(phone) and (first_word == "edit" or editing):
        handled = await _edit(store, llm, person, text, command, first_word == "edit")
        if handled is not None:
            return handled
        person = {**person, "asking": None}
    elif first_word == "edit" and not finished:
        return EDIT_FINISH_FIRST.format(question=QUESTIONS.get(step, ASK_EVENT_AGAIN))

    # Signed up before names existed: collect name, title, company, then rebuild.
    if finished and not is_bot_phone(phone) and (person.get("asking") or _missing_identity(person)):
        return await _update_identity(store, llm, person, text, command)

    if command == "matches":
        if finished:
            return await _top_three(store, llm, person)
        return NOT_DONE.format(question=QUESTIONS.get(step, ASK_EVENT_AGAIN))

    if command == "more" and finished:
        return await _top_three(store, llm, person, loose=True)

    if finished:
        try:
            handled = await _follow_up(store, llm, person, text, command)
        except Exception as exc:
            # Notes and LinkedIn requests need the v8 tables (schema.sql re-run).
            log.error("follow-up failed: %s", type(exc).__name__)
            handled = Result(NOT_READY)
        if handled is not None:
            return handled

    if step == "event_confirm":
        suggested = person.get("asking")
        typed = person.get("event_label") or "your event"
        label = (await label_for(store, suggested) if suggested else None) or (
            featured_event()[1] if suggested == featured_event()[0] else typed
        )
        # Two options when they typed an event: 1 (or its name) is the suggestion,
        # 2 (or the name they typed) keeps theirs.
        picked = _plain(text)
        two = bool(person.get("event_key"))
        if two and picked in ("1", _plain(label)):
            text, command = "yes", "yes"
        elif two and picked in ("2", _plain(typed)):
            command = "no"
        if suggested and is_yes(text):
            await store.upsert_person(
                {"phone": phone, "event_key": suggested, "event_label": label, "asking": None, "step": "name"}
            )
            return CONFIRMED.format(event=label)
        if (command in NO_WORDS or not suggested) and not person.get("event_key"):
            # They weren't sure and said no to the suggestion: ask again.
            await store.upsert_person({"phone": phone, "asking": None, "step": "event"})
            return ASK_EVENT_AGAIN
        if command in NO_WORDS or not suggested:
            await store.upsert_person({"phone": phone, "asking": None, "step": "name"})
            return KEPT.format(event=typed)
        step = "event"  # anything else is a new answer to "Which event?"

    if step == "event":
        return await _choose_event(store, phone, text)

    if step == "role":  # legacy step from before names: ask for the name instead
        await store.upsert_person({"phone": phone, "step": "name"})
        return UPDATE_NAME

    if not text:
        return QUESTIONS.get(step, NUDGE) if not finished else NUDGE

    if step == "name":
        name = clean_name(text)
        if not name:
            return Result(ASK_NAME_AGAIN, log_inbound="[name]")
        await store.upsert_person({"phone": phone, "name": name, "step": "title"})
        return _asked_title(name)

    if step == "title":
        title = clean_title(text)
        if not title:
            return ASK_TITLE_PLAIN
        await store.upsert_person({"phone": phone, "title": title, "step": "company"})
        return ASK_COMPANY

    if step == "company":
        company = clean_company(text)
        if not company:
            return ASK_COMPANY
        title = person.get("title") or ""
        await store.upsert_person(
            {"phone": phone, "company": company, "what_they_do": f"{title} at {company}", "step": "linkedin"}
        )
        return ASK_LINKEDIN

    if step == "linkedin":
        link = parse_linkedin(text)
        if not link and not is_skip(text):
            return Result(ASK_LINKEDIN_AGAIN, log_inbound="[linkedin?]")
        await store.upsert_person({"phone": phone, "linkedin": link, "step": "interests"})
        return Result(ASK_INTERESTS, log_inbound="[linkedin]" if link else None)

    if step == "interests":
        await store.upsert_person({"phone": phone, "interests_raw": text, "step": "wants"})
        return ASK_WANTS

    if step == "wants":
        person = {**person, "wants_raw": text}
        fields = await _build_profile(llm, person)
        await store.upsert_person({"phone": phone, "wants_raw": text, **fields, "step": "ready"})
        me = {**person, **fields}
        ranked, weak = await _lineup(store, me)
        matches = real(ranked)  # demo bots don't count and are never notified
        if not matches:
            await store.upsert_person({"phone": phone, "step": "waiting"})
        reply = you_are_in(
            len(matches), me.get("event_label") or "your event",
            demo=len(ranked) > len(matches),
            others=0 if any(not is_demo(m) for m in matches) else len([w for w in weak if not is_demo(w)]),
            demo_people=sum(is_bot_phone(m.get("phone")) for m in matches),
            web=person.get("source") == "web",
        )

        async def followup(deliver: Deliver) -> None:
            await notify_matches(store, llm, me, matches, deliver)

        # A sample profile sees its matches but is never announced to them.
        heads_up = followup if matches and not is_sample_id(phone) else None
        humans = [m for m in matches if not is_bot_phone(m.get("phone"))]
        fits, loose_fits = followups.split_fit(me, humans, True)
        if not fits and loose_fits:
            n = len(loose_fits)
            who = "1 person shares" if n == 1 else f"{n} people share"
            return Result(NO_EXACT_FIT.format(event=me.get("event_label") or "your event", who=who), heads_up)
        # Strong fits: show the list straight away, no "Reply YES" step.
        if fits:
            shown = await _top_three(store, llm, {**me, "step": "ready"})
            text = shown.reply if isinstance(shown, Result) else shown
            logged = shown.log_reply if isinstance(shown, Result) else None
            return Result(f"{YOU_ARE_IN_LIST}\n{text}", heads_up,
                          log_reply=f"{YOU_ARE_IN_LIST}\n{logged}" if logged else None)
        return Result(reply, heads_up)

    # Finished: "ready" or "waiting".
    if is_yes(text):
        return await _top_three(store, llm, person)
    return NUDGE


async def _build_profile(llm: LLM, person: dict[str, Any]) -> dict[str, Any]:
    """LLM extraction (title drives role) + embedding of the profile string."""
    title, company = person.get("title") or "", person.get("company") or ""
    what = person.get("what_they_do") or (f"{title} at {company}" if title and company else title)
    profile = await llm.extract_profile(
        {
            "event": person.get("event_label") or "",
            "title": title,
            "company": company,
            "what_they_do": what or "",
            "interests": person.get("interests_raw") or "",
            "wants": person.get("wants_raw") or "",
        }
    )
    summary = profile_text(profile, title=title, company=company)
    embedding = await llm.embed(summary)
    return {**profile, "profile_text": summary, "embedding": embedding}


def _asked_title(name: str) -> Result:
    """Ask for the title by first name, but keep the name out of the turns log."""
    return Result(
        ASK_TITLE.format(first=first_name(name)),
        log_inbound="[name]",
        log_reply=ASK_TITLE.format(first="[name]"),
    )


SIGNUP_ORDER = ("event", "name", "title", "company", "linkedin", "interests", "wants")


def answered_step(person: dict[str, Any] | None) -> str | None:
    """The sign-up question a message sent now would answer (event_confirm counts as
    the event), or None. The browser puts an edit icon under such answers."""
    step = (person or {}).get("step")
    step = "event" if step == "event_confirm" else step
    return step if step in SIGNUP_ORDER else None


async def rewind(store: Store, phone: str, step: str) -> bool:
    """Edit an earlier answer: go back to that question so the next message answers it.
    Only to a question already reached, so nobody can skip ahead."""
    person = await store.get_person(phone)
    if not person or step not in SIGNUP_ORDER:
        return False
    current = "event" if person.get("step") == "event_confirm" else person.get("step")
    if current not in FINISHED_STEPS and (
        current not in SIGNUP_ORDER or SIGNUP_ORDER.index(step) > SIGNUP_ORDER.index(current)
    ):
        return False
    await store.upsert_person({"phone": phone, "step": step, "asking": None})
    return True


async def _go_back(store: Store, person: dict[str, Any]) -> str:
    """BACK during sign-up: ask the previous question again."""
    step = "event" if person["step"] == "event_confirm" else person["step"]
    if step not in SIGNUP_ORDER or step == "event":
        await store.upsert_person({"phone": person["phone"], "asking": None, "step": "event"})
        return BACK_FIRST.format(question=ASK_EVENT_AGAIN)
    prev = SIGNUP_ORDER[SIGNUP_ORDER.index(step) - 1]
    await store.upsert_person({"phone": person["phone"], "asking": None, "step": prev})
    return BACK_TO.format(question=QUESTIONS[prev])


def _profile_lines(person: dict[str, Any]) -> str:
    values = {
        "event": person.get("event_label"), "name": person.get("name"), "title": person.get("title"),
        "company": person.get("company"), "linkedin": person.get("linkedin") or "(none)",
        "interests": person.get("interests_raw"), "wants": person.get("wants_raw"),
    }
    return "\n".join(f"{i}. {label}: {values[key] or '-'}" for i, (key, label) in enumerate(EDIT_FIELDS, start=1))


def _edit_field(word: str) -> str | None:
    word = word.strip().strip(".:#").lower()
    if word.isdigit() and 1 <= int(word) <= len(EDIT_FIELDS):
        return EDIT_FIELDS[int(word) - 1][0]
    return EDIT_WORDS.get(re.sub(r"[^a-z]", "", word.split()[0]) if word.split() else "")


async def _edit(
    store: Store, llm: LLM, person: dict[str, Any], text: str, command: str, fresh: bool
) -> str | Result | None:
    """EDIT: show the profile with numbers, then change one answer. None means
    "not an edit after all" (MATCHES, DASHBOARD…), so the message is handled as usual."""
    phone, asking = person["phone"], str(person.get("asking") or "")
    if fresh:
        rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        field = _edit_field(rest) if rest else None
        if field:
            await store.upsert_person({"phone": phone, "asking": f"edit:{field}"})
            return EDIT_ASK[field]
        await store.upsert_person({"phone": phone, "asking": "edit"})
        return Result(EDIT_MENU.format(fields=_profile_lines(person)), log_reply="[profile]")
    if command in ("done", "cancel", "stop", "nothing", "keep", "no"):
        await store.upsert_person({"phone": phone, "asking": None})
        return EDIT_KEPT
    if command in ("matches", "dashboard", "reset", "help") or command.startswith(("met", "linkedin")) and asking == "edit":
        await store.upsert_person({"phone": phone, "asking": None})
        return None

    if asking == "edit":
        field = _edit_field(text)
        if not field:
            return EDIT_WHICH
        await store.upsert_person({"phone": phone, "asking": f"edit:{field}"})
        return EDIT_ASK[field]

    if asking.startswith("editpick|"):
        # "Did you mean …?" while changing the event: 1 = suggestion, 2 = what they typed.
        _, suggest_key, typed_key, typed_label = asking.split("|", 3)
        suggest_label = await label_for(store, suggest_key) or typed_label
        picked = _plain(text)
        if picked in ("1", _plain(suggest_label)) or is_yes(text):
            key, label = suggest_key, suggest_label
        elif picked in ("2", _plain(typed_label)) or command in NO_WORDS:
            key, label = typed_key, typed_label
        else:
            return "Reply 1 or 2."
        await store.upsert_person(
            {"phone": phone, "event_key": key, "event_label": label, "asking": None, "step": "ready"}
        )
        return EDIT_SAVED.format(field="event")

    field = asking.split(":", 1)[1] if ":" in asking else ""
    updates: dict[str, Any] = {}
    log_inbound: str | None = None
    if field == "event":
        choice = await resolve_event(store, text)
        if not choice:
            return EDIT_ASK["event"]
        if choice.suggest_key:
            await store.upsert_person(
                {"phone": phone, "asking": f"editpick|{choice.suggest_key}|{choice.key}|{choice.label}"}
            )
            return DID_YOU_MEAN.format(suggested=choice.suggest_label, typed=choice.typed_label)
        updates = {"event_key": choice.key, "event_label": choice.label, "event_link": choice.link, "step": "ready"}
    elif field == "name":
        name = clean_name(text)
        if not name:
            return Result(ASK_NAME_AGAIN, log_inbound="[name]")
        updates, log_inbound = {"name": name}, "[name]"
    elif field == "title":
        title = clean_title(text)
        if not title:
            return ASK_TITLE_PLAIN
        updates = {"title": title}
    elif field == "company":
        company = clean_company(text)
        if not company:
            return ASK_COMPANY
        updates = {"company": company}
    elif field == "linkedin":
        link = parse_linkedin(text)
        if not link and not is_skip(text):
            return Result(ASK_LINKEDIN_AGAIN, log_inbound="[linkedin?]")
        updates, log_inbound = {"linkedin": link}, "[linkedin]"
    elif field == "interests":
        updates = {"interests_raw": text}
    elif field == "wants":
        updates = {"wants_raw": text}
    else:
        await store.upsert_person({"phone": phone, "asking": None})
        return None

    merged = {**person, **updates}
    if field in ("title", "company"):
        updates["what_they_do"] = merged["what_they_do"] = f"{merged.get('title') or ''} at {merged.get('company') or ''}"
    if field in ("title", "company", "interests", "wants"):
        updates.update(await _build_profile(llm, merged))  # role, tags and embedding follow the new answer
    await store.upsert_person({"phone": phone, **updates, "asking": None})
    label = dict(EDIT_FIELDS)[field].lower().replace("linkedin", "LinkedIn")
    return Result(EDIT_SAVED.format(field=label), log_inbound=log_inbound)


def _missing_identity(person: dict[str, Any]) -> bool:
    return not (person.get("name") and person.get("title") and person.get("company"))


async def _update_identity(
    store: Store, llm: LLM, person: dict[str, Any], text: str, command: str
) -> str | Result:
    phone, asking = person["phone"], person.get("asking")
    if not asking:
        field = "name" if not person.get("name") else "title" if not person.get("title") else "company"
        await store.upsert_person({"phone": phone, "asking": field})
        first = UPDATE_NAME if field == "name" else f"Quick update: {QUESTIONS[field]}"
        return first
    if command == "matches" or not text:
        return f"First, {QUESTIONS[asking][:1].lower()}{QUESTIONS[asking][1:]}"

    if asking == "name":
        name = clean_name(text)
        if not name:
            return Result(ASK_NAME_AGAIN, log_inbound="[name]")
        updates: dict[str, Any] = {"name": name}
        reply = ASK_TITLE.format(first=first_name(name))
        log_inbound: str | None = "[name]"
        log_reply: str | None = ASK_TITLE.format(first="[name]")
    elif asking == "title":
        title = clean_title(text)
        if not title:
            return ASK_TITLE_PLAIN
        updates, reply, log_inbound, log_reply = {"title": title}, ASK_COMPANY, None, None
    else:
        company = clean_company(text)
        if not company:
            return ASK_COMPANY
        updates, reply, log_inbound, log_reply = {"company": company}, UPDATE_DONE, None, None

    merged = {**person, **updates}
    nxt = None if not _missing_identity(merged) else (
        "name" if not merged.get("name") else "title" if not merged.get("title") else "company"
    )
    if nxt is None:
        merged["what_they_do"] = f"{merged['title']} at {merged['company']}"
        fields = await _build_profile(llm, merged)
        await store.upsert_person(
            {"phone": phone, **updates, "what_they_do": merged["what_they_do"], **fields, "asking": None}
        )
        return Result(UPDATE_DONE, log_inbound=log_inbound)
    await store.upsert_person({"phone": phone, **updates, "asking": nxt})
    if nxt != {"name": "title", "title": "company"}.get(asking):
        reply, log_reply = QUESTIONS[nxt], None
    return Result(reply, log_inbound=log_inbound, log_reply=log_reply)


async def _ranked(store: Store, me: dict[str, Any]) -> list[dict[str, Any]]:
    return (await _lineup(store, me))[0]


async def _lineup(store: Store, me: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(matches incl. demo bots, real people at the event below the bar)."""
    candidates = [c for c in await store.match_people(me["id"], me["event_key"], CANDIDATE_LIMIT)
                  if not is_sample_id(c.get("phone"))]
    return rank(me, candidates), below_bar(me, candidates)


async def _top_three(store: Store, llm: LLM, me: dict[str, Any], loose: bool = False) -> str | Result:
    """Their match list. Strong fits first: real people who are exactly who they
    asked to meet, best fit first, then an offer of the loose fits (MORE), then a
    "Bots for demo" section. `loose`: the loose fits alone, numbered after the
    strong ones so MET 4 / LINKEDIN 4 mean the same everywhere.

    With no strong fits, the loose fits (or, below the bar, the real people at
    the event), so nobody is told they're alone when they aren't. With no real
    people at all, the demo profiles alone, clearly marked."""
    event = me.get("event_label") or "your event"
    people, demos, strong = await followups.lineup(store, me)
    if not people and not demos:
        return (STILL_WAITING_WEB if me.get("source") == "web" else STILL_WAITING).format(event=event)
    if me.get("step") == "waiting" and strong:
        await store.upsert_person({"phone": me["phone"], "step": "ready"})
    fits, loose_fits = followups.split_fit(me, people, strong)

    def entries(group, texts, numbered=True, start=1):
        out = []
        for i, (m, (why, opener)) in enumerate(zip(group, texts), start=start):
            out.append(f"{i}. {describe(m)}: {why}" if numbered else f"- {describe(m)}: {why}")
            out.append(OPEN_WITH.format(opener=opener))
        return out

    primary = fits or people  # the group the first list is drawn from
    later = primary[SHOWN_FIRST:]  # same group, past the first 3
    loose_later = loose_fits if fits else []

    if loose:
        if not later and not loose_later:
            return NO_LOOSE.format(event=event) if primary else await _top_three(store, llm, me)
        out, n = [], SHOWN_FIRST + 1
        for group, header in ((later, MORE_HEADER), (loose_later, LOOSE_HEADER)):
            group = group[: followups.MAX_LISTED]
            if group:
                out.append(header.format(event=event))
                out += entries(group, await _match_copy(store, llm, me, group), start=n)
            n = len(primary) + 1  # loose fits keep their place after the whole group
        out.append(HOW_TO_MEET.format(event=event))
        return await _with_dashboard(store, me, out)

    listed = primary[:SHOWN_FIRST]
    # Demo bots only fill an empty room; next to real people they're noise.
    demos = [] if fits else demos
    copy = await _match_copy(store, llm, me, listed + demos)
    mine, demo_copy = copy[: len(listed)], copy[len(listed):]

    if not listed:
        out = [(DEMO_HEADER_ONE if len(demos) == 1 else DEMO_HEADER).format(event=event, n=len(demos))]
        out += entries(demos, demo_copy)
        out.append(DEMO_NOTE.format(event=event))
        return await _with_dashboard(store, me, out)

    if not strong:
        out = [WEAK_HEADER.format(event=event)]
    elif not fits:
        out = [NO_EXACT_HEADER.format(event=event)]
    else:
        out = [RANKED_HEADER.format(event=event) if len(listed) > 1 else f"Your match at {event}:"]
    out += entries(listed, mine)
    out.append(HOW_TO_MEET.format(event=event))
    if later:
        k = len(later)
        more = f"{k} more " + ("who you asked to meet" if fits else ("person" if k == 1 else "people")) + f" at {event}"
        if loose_later:
            more += f", plus {len(loose_later)} loose fit" + ("" if len(loose_later) == 1 else "s")
        out.append(MORE_OFFER.format(more=more))
    elif loose_later:
        n = len(loose_later)
        out.append(LOOSE_OFFER.format(who="1 more person is" if n == 1 else f"{n} more people are",
                                      share="shares" if n == 1 else "share"))
    if demos:
        out.append(BOTS_HEADER)
        out += entries(demos, demo_copy, numbered=False)
    return await _with_dashboard(store, me, out)


def public_url() -> str:
    return (os.getenv("PUBLIC_URL", "").strip() or DEFAULT_PUBLIC_URL).rstrip("/")


async def _dashboard_link(store: Store, me: dict[str, Any]) -> str | None:
    if is_bot_phone(me.get("phone")):
        return None
    try:
        token = await followups.ensure_token(store, me)
    except Exception as exc:
        log.warning("dashboard link unavailable: %s", type(exc).__name__)
        return None
    return followups.dashboard_url(public_url(), token) if token else None


async def _with_dashboard(store: Store, me: dict[str, Any], out: list[str]) -> Result:
    """The list, then how to follow up and the private dashboard link. The link
    is a secret, so the public turns log shows "[dashboard link]" instead."""
    out = [*out, FOLLOW_UP_HELP]
    url = await _dashboard_link(store, me)
    if not url:
        return Result("\n".join(out))
    line = DASHBOARD_LINE.format(url=url)
    return Result("\n".join([*out, line]), log_reply="\n".join([*out, DASHBOARD_LINE.format(url="[dashboard link]")]))


async def _follow_up(store: Store, llm: LLM, me: dict[str, Any], text: str, command: str) -> Result | None:
    """MET, LINKEDIN, DASHBOARD, and YES / NO / a link in answer to a LinkedIn
    request. None if the text isn't one of these."""
    link = parse_linkedin(text)

    # Someone asked for their LinkedIn and this answers it.
    if command in YES_SHARE or command in NO_WORDS or link:
        request = await followups.pending_for(store, me)
        if request:
            share = command not in NO_WORDS
            outcome = await followups.answer_request(store, me, request, share, link)
            return _outcome(store, outcome, log_inbound="[linkedin]" if link else None)
        if link:
            await store.upsert_person({"phone": me["phone"], "linkedin": link})
            return Result(LINKEDIN_SAVED, log_inbound="[linkedin]")

    if command == "dashboard":
        url = await _dashboard_link(store, me)
        if not url:
            return Result(NO_DASHBOARD)
        return Result(DASHBOARD_REPLY.format(url=url), log_reply=DASHBOARD_REPLY.format(url="[dashboard link]"))

    m = re.match(r"^\s*met\b[\s:,-]*(.*)$", text, re.IGNORECASE | re.DOTALL)
    if m:
        rest = m.group(1).strip()
        if not rest:
            return Result(MET_HELP)
        people, demos, _ = await followups.lineup(store, me)
        ref, note = _split_ref(rest, people, demos)
        other = followups.find(people, demos, ref) if ref else None
        if not other:
            return Result(WHO_IS_THAT.format(ref=(ref or rest)[:30]), log_inbound="MET [note]")
        memo = await followups.add_note(store, llm, me, other, note)
        reply = MEMO_SAVED.format(first=followups.short_name(other), summary=memo["summary"], note=memo["linkedin_note"])
        reply += MEMO_DEMO if is_demo(other) else MEMO_ASK.format(ref=ref)
        return Result(reply, log_inbound="MET [note]", log_reply="[note saved]")

    m = re.match(r"^\s*linked\s*in\b(?!\.)[\s:,-]*(.*)$", text, re.IGNORECASE | re.DOTALL)
    if m:
        rest = m.group(1).strip()
        if link:
            await store.upsert_person({"phone": me["phone"], "linkedin": link})
            return Result(LINKEDIN_SAVED, log_inbound="LINKEDIN [linkedin]")
        if not rest:
            return Result(LINKEDIN_HELP)
        people, demos, _ = await followups.lineup(store, me)
        other = followups.find(people, demos, rest)
        if not other:
            return Result(WHO_IS_THAT.format(ref=rest[:30]))
        return _outcome(store, await followups.ask_linkedin(store, me, other))
    return None


YES_SHARE = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "share", "shareit", "yesshare", "yesplease"}


def _split_ref(rest: str, people: list[dict[str, Any]], demos: list[dict[str, Any]]) -> tuple[str, str]:
    """"2: we talked about evals" -> ("2", "we talked about evals");
    "Bot 13 - chess" -> ("Bot 13", "chess"); "Priya talked RAG" -> ("Priya", "talked RAG")."""
    parts = re.split(r":| - | — ", rest, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    words = rest.split()
    if len(words) >= 2 and followups.find(people, demos, " ".join(words[:2])):
        return " ".join(words[:2]), " ".join(words[2:])
    return words[0], " ".join(words[1:])


def _outcome(store: Store, outcome: "followups.Outcome", log_inbound: str | None = None) -> Result:
    """A reply, plus texts to other people sent after it."""
    if not outcome.deliveries:
        return Result(outcome.message, log_inbound=log_inbound, log_reply=_redact_links(outcome.message))

    async def followup(deliver: Deliver) -> None:
        for phone, source, text, logged in outcome.deliveries:
            await store.log_turn(phone, "out", logged, source)
            try:
                await deliver(phone, source, text)
            except Exception:
                log.exception("follow-up delivery failed")

    return Result(outcome.message, followup, log_inbound=log_inbound, log_reply=_redact_links(outcome.message))


def _redact_links(text: str) -> str:
    return re.sub(r"https?://(?:www\.)?linkedin\.com/in/\S+", "[linkedin]", text)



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
    finished profiles at the same event, texters and browser testers alike.
    Each heads-up goes by the recipient's own kind: a text for texters, only a
    log line for browser testers (they have no phone).
    """
    event = newcomer.get("event_label") or "your event"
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
            text = HEADS_UP.format(event=event, who=describe(newcomer), reason=_reason_fragment(reason))
            if other.get("step") == "waiting":
                await store.upsert_person({"phone": other["phone"], "step": "ready"})
            source = other.get("source") or source_of(other["phone"])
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
