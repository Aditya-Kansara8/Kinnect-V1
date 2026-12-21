"""After the match list: who's in your list, notes on people you met, LinkedIn
requests that need a yes, and the private dashboard link.

Text commands (in app/brain.py) and the dashboard API (in app/main.py) both use
these functions, so texting and the dashboard always agree.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

from .bots import is_bot_phone, is_sample_id
from .llm import LLM, _no_dashes
from .matching import below_bar, rank
from .people import describe, first_name
from .store import LINKEDIN_MAX_PER_HOUR, Store

log = logging.getLogger("kinnect.followups")

CANDIDATE_LIMIT = 200
COPY_VERSION = 3  # v20: who-you-want written by the app, shared claims checked, no dashes
MAX_LISTED = 25  # real people in one list; the rest are counted
DEMO_SHOWN = 3  # demo profiles shown under "Bots for demo"

LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9_%-]{2,100})/?", re.IGNORECASE)
SKIP_WORDS = {"skip", "no", "none", "nope", "na", "n/a", "pass", "later", "dont have one", "i dont have one", "nah"}

ASK_SENT = "Asked {first} for their LinkedIn. If they say yes, it'll show up here and on your dashboard."
ASK_AGAIN = "You already asked {first}. If they say yes, it'll show up here and on your dashboard."
ALREADY_SHARED = "{first} already shared their LinkedIn: {url}"
ASK_LIMIT = f"You've sent {LINKEDIN_MAX_PER_HOUR} LinkedIn requests in the last hour. Try again a bit later."
DEMO_NO_LINKEDIN = "{who} is a demo profile, so there's no LinkedIn to ask for."
LI_ASK_HAS = (
    "{who} matched with you at {event} and would like your LinkedIn. "
    "Reply YES to share it, or NO. Your number stays private either way."
)
LI_ASK_NONE = (
    "{who} matched with you at {event} and would like your LinkedIn. "
    "Reply with your LinkedIn link to share it, or NO. Your number stays private either way."
)
NEED_LINK = "Send your LinkedIn link (linkedin.com/in/...) and I'll share it with them. Or reply NO."
SHARED_TO = "{who} shared their LinkedIn with you: {url}"
SHARED_DONE = "Shared your LinkedIn with {first}."
DECLINED = "OK, not shared. They won't be told."


@dataclass
class Outcome:
    message: str
    # Texts to send to other people: (phone, source, text, what to log instead).
    deliveries: list[tuple[str, str, str, str]] = field(default_factory=list)


def is_demo(m: dict[str, Any]) -> bool:
    return bool(m.get("match_everyone")) or is_bot_phone(m.get("phone"))


def parse_linkedin(text: str | None) -> str | None:
    """Any linkedin.com/in/<name> link -> https://www.linkedin.com/in/<name>."""
    m = LINKEDIN_RE.search(text or "")
    return f"https://www.linkedin.com/in/{m.group(1)}" if m else None


def is_skip(text: str) -> bool:
    return re.sub(r"[^a-z/ ]+", "", (text or "").lower()).strip() in SKIP_WORDS


def short_name(p: dict[str, Any]) -> str:
    """First name for people, the full "Bot 13" for demo profiles."""
    if is_bot_phone(p.get("phone")):
        return (p.get("name") or "").strip() or "This demo profile"
    return first_name(p.get("name")) or "They"


# --- who's in your list --------------------------------------------------------

async def lineup(store: Store, me: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """(people, demo profiles, whether anyone clears the bar).

    People: every real person who fits, best fit first; if nobody clears the
    bar, the real people at the event who don't. Demo profiles: the best few.
    The match list, the numbers in MET 2 / LINKEDIN 2, and the dashboard all
    come from here."""
    candidates = [c for c in await store.match_people(me["id"], me["event_key"], CANDIDATE_LIMIT)
                  if not is_sample_id(c.get("phone"))]
    ranked = _dedupe(rank(me, candidates))
    strong = [m for m in ranked if not is_demo(m)]
    people = strong or _dedupe([m for m in below_bar(me, candidates) if not is_demo(m)])
    demos = [m for m in ranked if is_demo(m)][:DEMO_SHOWN]
    return people, demos, bool(strong)


def _dedupe(people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One card per person: the same name, title and company twice (a test
    signup made twice) shows once, the better-ranked one."""
    seen, out = set(), []
    for p in people:
        key = tuple((p.get(k) or "").strip().lower() for k in ("name", "title", "company"))
        if key in seen and any(key):
            continue
        seen.add(key)
        out.append(p)
    return out


def split_fit(me: dict[str, Any], people: list[dict[str, Any]], strong: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(strong fits, loose fits). Strong: exactly the kind of person `me` asked
    to meet. Loose: everyone else who matches (a shared interest, or they want
    someone like `me`). With no wants given, every match is a strong fit; below
    the bar, nobody is."""
    from .matching import wanted

    if not strong:
        return [], list(people)
    if not me.get("wants_roles"):
        return list(people), []
    return [p for p in people if wanted(me, p)], [p for p in people if not wanted(me, p)]


def numbered(people: list[dict[str, Any]], demos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What "2" means in MET 2 / LINKEDIN 2: the numbers shown in the list
    (people when there are any, otherwise the demo profiles)."""
    return people[:MAX_LISTED] if people else demos


def find(people: list[dict[str, Any]], demos: list[dict[str, Any]], ref: str) -> dict[str, Any] | None:
    """A person in the list by number ("2") or name ("Priya", "Bot 13")."""
    ref = ref.strip().strip(".:,-#").strip()
    if not ref:
        return None
    if ref.isdigit():
        n = int(ref)
        shown = numbered(people, demos)
        return shown[n - 1] if 1 <= n <= len(shown) else None
    key = re.sub(r"[^a-z0-9]", "", ref.lower())
    everyone = people + demos
    for p in everyone:  # full name first ("Bot 13", "Priya Shah")
        if re.sub(r"[^a-z0-9]", "", (p.get("name") or "").lower()) == key:
            return p
    for p in everyone:
        if re.sub(r"[^a-z0-9]", "", (first_name(p.get("name")) or "").lower()) == key:
            return p
    return None


# --- "why" and "Open with" lines, saved per pair ------------------------------

def copy_sig(me: dict[str, Any], other: dict[str, Any]) -> str:
    """Changes whenever either profile changes, so saved lines are rewritten then."""
    def fields(p: dict[str, Any]) -> list[Any]:
        return [p.get("role"), sorted(p.get("tags") or []), sorted(p.get("wants_roles") or []),
                p.get("title"), p.get("company")]
    # COPY_VERSION: bump when the prompt changes, so old saved lines are rewritten.
    return hashlib.sha256(json.dumps([COPY_VERSION, fields(me), fields(other)]).encode()).hexdigest()[:16]


async def match_copy(store: Store, llm: LLM, me: dict[str, Any], people: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(why, opener) for each person. Lines the model already wrote for this pair
    are reused, so a repeat MATCHES is instant; only new or changed pairs go to
    the model. The saved lines are a cache: if storage fails, they're just rewritten."""
    if not people:
        return []
    try:
        saved = await store.get_match_copy(me["id"])
    except Exception as exc:
        log.warning("saved match lines unavailable: %s", type(exc).__name__)
        saved = {}
    sigs = [copy_sig(me, p) for p in people]
    out: list[tuple[str, str] | None] = [None] * len(people)
    todo = []
    for i, (p, sig) in enumerate(zip(people, sigs)):
        row = saved.get(p.get("id"))
        if row and row.get("sig") == sig and row.get("why") and row.get("opener"):
            out[i] = (row["why"], row["opener"])
        else:
            todo.append(i)
    if todo:
        fresh = await llm.match_copy(me, [people[i] for i in todo])
        rows = []
        for i, item in zip(todo, fresh):
            out[i] = (item[0], item[1])
            if len(item) < 3 or item[2]:  # fallback lines (model unavailable) aren't saved
                rows.append({"person_id": me["id"], "matched_person_id": people[i]["id"],
                             "why": item[0], "opener": item[1], "sig": sigs[i]})
        try:
            await store.save_match_copy(rows)
        except Exception as exc:
            log.warning("could not save match lines: %s", type(exc).__name__)
    return [o for o in out if o is not None]


# --- dashboard link ------------------------------------------------------------

async def ensure_token(store: Store, me: dict[str, Any]) -> str | None:
    """The secret in their dashboard link, made on first use. None if it can't be
    saved yet (schema.sql not re-run)."""
    if me.get("dash_token"):
        return me["dash_token"]
    token = secrets.token_urlsafe(18)
    await store.upsert_person({"phone": me["phone"], "dash_token": token})
    saved = await store.get_person(me["phone"])
    if not saved or saved.get("dash_token") != token:
        return None
    me["dash_token"] = token
    return token


def dashboard_url(public_url: str, token: str) -> str:
    return f"{public_url.rstrip('/')}/me/{token}"


# --- notes on people you met ---------------------------------------------------

async def add_note(store: Store, llm: LLM, me: dict[str, Any], other: dict[str, Any], note: str) -> dict[str, Any]:
    """Save "I met them" with a note: summary and LinkedIn note from the model."""
    event = me.get("event_label") or "the event"
    note = re.sub(r"\s+", " ", note or "").strip()[:2000]
    summary, li_note = await llm.memo(me, other, event, note)
    row = {
        "person_id": me["id"], "matched_person_id": other["id"],
        "transcript": note, "summary": summary, "linkedin_note": li_note,
    }
    await store.save_memo(row)
    return row


# --- LinkedIn requests ---------------------------------------------------------

async def ask_linkedin(store: Store, me: dict[str, Any], other: dict[str, Any]) -> Outcome:
    """Ask `other` for their LinkedIn. They're asked by text (or on their
    dashboard) and it's shared only if they say yes."""
    first = short_name(other)
    if is_demo(other):
        return Outcome(DEMO_NO_LINKEDIN.format(who=first))
    if other.get("id") == me.get("id"):
        return Outcome("That's you!")
    status = await store.request_linkedin(me["id"], other["id"], LINKEDIN_MAX_PER_HOUR)
    if status == "limit":
        return Outcome(ASK_LIMIT)
    if status == "duplicate":
        mine = [r for r in await store.linkedin_requests(me["id"])
                if r["requester_id"] == me["id"] and r["target_id"] == other["id"]]
        if mine and mine[0]["status"] == "approved":
            target = await store.get_person_by_id(other["id"]) or {}
            if target.get("linkedin"):
                return Outcome(ALREADY_SHARED.format(first=first, url=target["linkedin"]))
        return Outcome(ASK_AGAIN.format(first=first))
    target = await store.get_person_by_id(other["id"]) or other
    deliveries = []
    if (target.get("source") or "sms") == "sms" and not is_bot_phone(target.get("phone")):
        ask = LI_ASK_HAS if target.get("linkedin") else LI_ASK_NONE
        text = ask.format(who=describe(me), event=me.get("event_label") or "your event")
        deliveries.append((target["phone"], "sms", text, ask.format(who="[match]", event=me.get("event_label") or "your event")))
    return Outcome(ASK_SENT.format(first=first), deliveries)


async def pending_for(store: Store, me: dict[str, Any]) -> dict[str, Any] | None:
    """The oldest LinkedIn request waiting on `me`'s answer."""
    try:
        rows = await store.linkedin_requests(me["id"])
    except Exception as exc:  # table missing until schema.sql is re-run: no requests yet
        log.warning("LinkedIn requests unavailable: %s", type(exc).__name__)
        return None
    waiting = [r for r in rows if r["target_id"] == me["id"] and r["status"] == "pending"]
    return waiting[0] if waiting else None


async def answer_request(
    store: Store, me: dict[str, Any], request: dict[str, Any], share: bool, link: str | None = None
) -> Outcome:
    """`me` says yes or no to one LinkedIn request."""
    requester = await store.get_person_by_id(request["requester_id"]) or {}
    first = short_name(requester) if requester else "them"
    if not share:
        await store.answer_linkedin(request["id"], "declined")
        return Outcome(DECLINED)
    url = link or me.get("linkedin")
    if not url:
        return Outcome(NEED_LINK)
    if link and link != me.get("linkedin"):
        await store.upsert_person({"phone": me["phone"], "linkedin": link})
        me["linkedin"] = link
    await store.answer_linkedin(request["id"], "approved")
    deliveries = []
    if requester and (requester.get("source") or "sms") == "sms" and not is_bot_phone(requester.get("phone")):
        deliveries.append((requester["phone"], "sms", SHARED_TO.format(who=describe(me), url=url),
                           SHARED_TO.format(who="[match]", url="[linkedin]")))
    return Outcome(SHARED_DONE.format(first=first), deliveries)


# --- the dashboard -------------------------------------------------------------

async def board(store: Store, llm: LLM, me: dict[str, Any]) -> dict[str, Any]:
    """Everything the dashboard shows. Never includes phone numbers or anyone
    else's LinkedIn unless they approved `me`'s request."""
    people, demos, strong = await lineup(store, me)
    listed = people[:MAX_LISTED]
    shown_numbers = {id(p): i for i, p in enumerate(numbered(people, demos), start=1)}
    fit_ids = {p["id"] for p in split_fit(me, people, strong)[0]}
    if fit_ids:
        demos = []  # same as the chat: demo bots only when nobody real fits
    copy = await match_copy(store, llm, me, listed + demos)
    # Notes saved before v17 may still have em dashes: clean them on the way out.
    memos = {m["matched_person_id"]: {**m, "linkedin_note": _no_dashes(m.get("linkedin_note") or "")}
             for m in await store.list_memos(me["id"])}
    requests = await store.linkedin_requests(me["id"])
    asked = {r["target_id"]: r for r in requests if r["requester_id"] == me["id"]}

    async def card(p: dict[str, Any], why: str, opener: str) -> dict[str, Any]:
        req = asked.get(p["id"])
        li: dict[str, Any] = {"status": "none"}
        if req:
            li = {"status": "asked"}  # declined looks the same: no pressure
            if req["status"] == "approved":
                target = await store.get_person_by_id(p["id"]) or {}
                if target.get("linkedin"):
                    li = {"status": "shared", "url": target["linkedin"]}
        memo = memos.get(p["id"])
        return {
            "id": p["id"],
            "n": shown_numbers.get(id(p)),
            "name": short_name(p),
            "label": describe(p),
            "why": why,
            "opener": opener,
            "demo": is_demo(p),
            "met": memo is not None,
            "memo": {k: memo[k] for k in ("summary", "linkedin_note", "transcript")} if memo else None,
            "linkedin": li,
        }

    cards = [await card(p, w, o) for p, (w, o) in zip(listed + demos, copy)]
    for c in cards:
        c["loose"] = not c["demo"] and c["id"] not in fit_ids
    incoming = []
    for r in requests:
        if r["target_id"] == me["id"] and r["status"] == "pending":
            who = await store.get_person_by_id(r["requester_id"])
            if who:
                incoming.append({"id": r["id"], "from": describe(who)})
    known = {c["id"]: c for c in cards}
    met = []
    for m in memos.values():
        c = known.get(m["matched_person_id"])
        label = c["label"] if c else None
        if not label:
            other = await store.get_person_by_id(m["matched_person_id"])
            label = describe(other) if other else "Someone you met"
        met.append({"id": m["matched_person_id"], "label": label, "summary": m["summary"],
                    "linkedin_note": m["linkedin_note"], "transcript": m["transcript"]})
    return {
        "me": {
            "name": first_name(me.get("name")) or "there",
            "event": me.get("event_label") or "your event",
            "linkedin": me.get("linkedin") or "",
            "texted": (me.get("source") or "sms") == "sms",
        },
        "strong": strong,
        "people": [c for c in cards if not c["demo"]],
        "demos": [c for c in cards if c["demo"]],
        "more": max(0, len(people) - len(listed)),
        "incoming": incoming,
        "met": met,
    }
