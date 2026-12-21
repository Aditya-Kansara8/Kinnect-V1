"""Kinnect v1: text START, share your event and a line about you, get matched."""

from __future__ import annotations

import html
import json
import logging
import re
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import followups, linq
from .bots import is_bot_phone
from .brain import answered_step, handle_message, rewind
from . import organizer
from .event_match import FEATURED_EVENT, featured_event, label_for, resolve_event
from .config import load_settings
from .demo_bots import demo_bots_enabled, seed_demo_bots
from .llm import LLM
from .ratelimit import RateLimiter
from .redact import redact_turn
from .store import MemoryStore, Store, SupabaseStore

logging.basicConfig(level=logging.INFO)
# httpx logs every request URL at INFO, and profile lookups put the phone number
# in the URL (phone=eq.+1…). Keep those out of the hosting logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("kinnect")

PAGE = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
QR_PAGE = (Path(__file__).parent / "qr.html").read_text(encoding="utf-8")
DASH_PAGE = (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")
ORG_PAGE = (Path(__file__).parent / "organizer.html").read_text(encoding="utf-8")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
VOICE_FALLBACK = "I can't listen to voice memos. Tip: tap the mic on your keyboard and just talk, and your phone types it for you."
# Static QR for sms:+14152945508?&body=START (regenerate with scripts/make_qr.py).
QR_SVG = (Path(__file__).parent / "static" / "qr-start.svg").read_text(encoding="utf-8")
WEB_ID_RE = re.compile(r"^web-[A-Za-z0-9-]{6,64}$")
SLOW_DOWN = "You're sending messages very fast. Give it a minute and try again."


def _env_int(name: str, default: int) -> int:
    import os

    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def visitor(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    client = httpx.AsyncClient(timeout=10)
    store: Store
    if settings.supabase_enabled:
        store = SupabaseStore(settings.supabase_url, settings.supabase_key, client)
    else:
        log.warning("Supabase is not configured; using in-memory storage")
        store = MemoryStore()
    app.state.settings = settings
    app.state.client = client
    app.state.store = store
    app.state.llm = LLM(settings)
    app.state.seen_events = OrderedDict()
    # Browser-tester messages per visitor per minute (each can call a paid model).
    app.state.brain_limit = RateLimiter(_env_int("BRAIN_RATE_LIMIT", 30))
    # Dashboard API calls per visitor per minute (notes call the model too).
    app.state.dash_limit = RateLimiter(_env_int("DASH_RATE_LIMIT", 60))
    if demo_bots_enabled():
        try:
            await seed_demo_bots(store, app.state.llm)
        except Exception:
            log.exception("seeding demo bots failed (run schema.sql?)")
    yield
    await client.aclose()


app = FastAPI(title="Kinnect", lifespan=lifespan)


class BrainIn(BaseModel):
    text: str = Field(..., max_length=1000)
    # Browser tester sessions use an id like "web-abc123"; it never sends a text.
    phone: str = Field("web-tester", max_length=80)
    # The chat beside the dashboard: the dashboard link's secret instead of a session id.
    token: str | None = Field(None, max_length=80)
    # Edit icon in the browser demo: re-answer this question ("event", "name", …).
    rewind: str | None = Field(None, max_length=20)


class BrainOut(BaseModel):
    reply: str
    # Tap-to-send answers for the browser demo (never personal answers).
    suggestions: list[str] = []
    # Which of the seven questions the tester is on, e.g. {"step": 2, "total": 6}; null when not in the questionnaire.
    progress: dict[str, int] | None = None
    # Set when a model (Nebius Token Factory, if configured) built this reply.
    model: str | None = None
    latency_ms: int | None = None
    # The question this message answered, so the browser can offer to edit it.
    answered: str | None = None
    # Hint for the input box, matched to the question being asked now.
    placeholder: str = "Say hi"


def answered_line(result) -> str | None:
    if not result.model:
        return None
    return f"Answered by {result.model} in {result.latency_ms} ms"


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok"}


def _deliverer(app: FastAPI):
    """Heads-up texts: SMS profiles get a Linq text. Browser-test profiles only
    ever match other browser tests, and nothing is texted for them; the
    heads-up is recorded in the turns log."""

    async def deliver(phone: str, source: str, text: str) -> None:
        if source == "sms":
            await linq.send_text(app.state.client, app.state.settings, phone, text)

    return deliver


async def _run_followup(app: FastAPI, followup) -> None:
    try:
        await followup(_deliverer(app))
    except Exception:
        log.exception("match notifications failed")


@app.post("/api/brain", response_model=BrainOut)
async def brain(body: BrainIn, request: Request, background: BackgroundTasks) -> BrainOut:
    if not request.app.state.brain_limit.allow(visitor(request)):
        raise HTTPException(status_code=429, detail=SLOW_DOWN)
    session, source = (body.phone if WEB_ID_RE.match(body.phone) else "web-tester"), "web"
    if body.token is not None:
        # Same conversation as their texts: replies show here and aren't texted.
        owner = await _owner(request, body.token)
        session, source = owner["phone"], owner.get("source") or "sms"
    store = request.app.state.store
    if body.rewind and body.token is None and not await rewind(store, session, body.rewind):
        raise HTTPException(status_code=409, detail="That answer can't be edited any more. Type it instead.")
    try:
        answered = answered_step(await store.get_person(session)) if body.token is None else None
        if body.text.strip().lower() == "start":
            answered = None  # START isn't an answer: no edit pencil under it
    except Exception:
        answered = None
    result = await handle_message(store, request.app.state.llm, session, body.text, source)
    if result.followup:
        background.add_task(_run_followup, request.app, result.followup)
    try:
        person = await request.app.state.store.get_person(session)
    except Exception:
        person = None
    step = (person or {}).get("step")
    suggestions = _suggestions(step, person)
    if suggestions == ["1", "2"]:  # name the two events on the buttons
        suggested = person.get("asking")
        try:
            label = await label_for(request.app.state.store, suggested)
        except Exception:
            label = None
        label = label or (featured_event()[1] if suggested == featured_event()[0] else None)
        if label:
            suggestions = [label, person["event_label"]]
    # A reply that asks for YES gets a Yes button.
    if YES_ASK_RE.search(result.reply or "") and "Yes" not in suggestions:
        suggestions = ["Yes", *suggestions]
    if "Reply MORE" in (result.reply or "") and "MORE" not in suggestions:
        suggestions = ["MORE", *suggestions]
    return BrainOut(
        reply=result.reply, model=result.model, latency_ms=result.latency_ms,
        suggestions=suggestions, progress=_progress(person), answered=answered,
        placeholder=_placeholder(step, person),
    )


QUESTION_STEPS = ("event", "name", "title", "company", "linkedin", "interests", "wants")


def _progress(person: dict | None) -> dict[str, int] | None:
    """Question number (1-7) the browser tester is answering now."""
    if not person:
        return None
    step = person.get("step")
    if step == "event_confirm":
        step = "event"
    if person.get("asking") and step in ("ready", "waiting"):
        return None  # finishing an older profile: not the six-question flow
    if step not in QUESTION_STEPS:
        return None
    return {"step": QUESTION_STEPS.index(step) + 1, "total": len(QUESTION_STEPS)}


PLACEHOLDERS = {
    "event": "Event name or Luma link",
    "event_confirm": "1 or 2",
    "name": "Your name",
    "title": "Your title, e.g. ML Engineer",
    "company": "Your company",
    "linkedin": "linkedin.com/in/you, or SKIP",
    "interests": "e.g. RAG, chess, climate",
    "wants": "e.g. founders, ML engineers",
    "ready": "MORE, MATCHES or DASHBOARD",
    "waiting": "MATCHES, EDIT or DASHBOARD",
}


def _placeholder(step: str | None, person: dict | None) -> str:
    asking = str((person or {}).get("asking") or "")
    if step in ("ready", "waiting") and asking == "edit":
        return "A number from 1 to 7, or DONE"
    if step in ("ready", "waiting") and asking.startswith("edit:"):
        return PLACEHOLDERS.get(asking[5:], "Your new answer")
    if step == "event_confirm" and not (person or {}).get("event_key"):
        return "YES or NO"
    return PLACEHOLDERS.get(step or "", "Say hi")


YES_ASK_RE = re.compile(r"Reply YES|Want (the list|to see|your match)", re.IGNORECASE)


def _suggestions(step: str | None, person: dict | None = None) -> list[str]:
    """Quick replies for the step the browser tester is on now."""
    asking = str((person or {}).get("asking") or "")
    if step in ("ready", "waiting") and asking == "edit":
        return ["Event", "Title", "Interests", "Who to meet", "Done"]
    if step in ("ready", "waiting") and asking == "edit:linkedin":
        return ["Skip"]
    if step in ("ready", "waiting") and asking.startswith("edit"):
        return []
    if step == "event_confirm" and person and person.get("event_key"):
        return ["1", "2"]  # "Did you mean …?" lists the two events as 1 and 2
    if step == "event":
        return [FEATURED_EVENT, "Not sure"]
    if step == "event_confirm":
        return ["Yes", "No"]
    if step == "linkedin":
        return ["Skip"]
    if step == "wants":
        return ["Founders", "ML engineers", "Designers"]
    if step == "waiting":
        return ["Yes", "MATCHES", "EDIT"]
    if step == "ready":
        return ["MATCHES", "DASHBOARD", "EDIT", "RESET"]
    return []


@app.post("/incoming")
async def incoming(request: Request, background: BackgroundTasks) -> JSONResponse:
    settings = request.app.state.settings
    raw = await request.body()

    if settings.linq_webhook_secret:
        headers = {k.lower(): v for k, v in request.headers.items()}
        if not linq.verify_signature(settings.linq_webhook_secret, raw, headers):
            raise HTTPException(status_code=401, detail="bad signature")

    try:
        event = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid json")

    seen: OrderedDict = request.app.state.seen_events
    event_id = event.get("event_id") or request.headers.get("webhook-id")
    if event_id:
        if event_id in seen:
            return JSONResponse({"ok": True, "duplicate": True})
        seen[event_id] = True
        while len(seen) > 5000:
            seen.popitem(last=False)

    parsed = linq.parse_message(event)
    if not parsed:
        return JSONResponse({"ok": True, "ignored": True})

    phone, text, audio = parsed
    if text:
        background.add_task(_reply_by_text, request.app, phone, text)
    else:
        background.add_task(_reply_to_voice, request.app, phone)
    return JSONResponse({"ok": True})


async def _reply_to_voice(app: FastAPI, phone: str) -> None:
    """An iMessage voice memo: Kinnect doesn't listen to audio, so point them to keyboard dictation."""
    if not is_bot_phone(phone):
        await app.state.store.log_turn(phone, "in", "[voice memo]", "sms")
        await app.state.store.log_turn(phone, "out", VOICE_FALLBACK, "sms")
        await linq.send_text(app.state.client, app.state.settings, phone, VOICE_FALLBACK)


async def _reply_by_text(app: FastAPI, phone: str, text: str) -> None:
    try:
        result = await handle_message(app.state.store, app.state.llm, phone, text, "sms")
    except Exception:
        log.exception("brain failed for inbound message")
        return
    line = answered_line(result)
    if line:
        log.info(line)
    if not is_bot_phone(phone):  # demo bots are never texted
        await linq.send_text(app.state.client, app.state.settings, phone, result.reply)
    if result.followup:
        await _run_followup(app, result.followup)


@app.get("/api/turns")
async def turns(request: Request, limit: int = 100) -> dict:
    limit = max(1, min(limit, 500))
    rows = await request.app.state.store.list_turns(limit)
    return {"turns": [redact_turn(r) for r in rows]}


# Kinnect's Linq number. LINQ_NUMBER overrides it.
DEFAULT_NUMBER = "+14152945508"


def _pretty_number(number: str) -> str:
    """+14152945508 -> +1 (415) 294-5508; anything else is shown as given."""
    digits = re.sub(r"\D", "", number)
    if len(digits) == 11 and digits.startswith("1"):
        return f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    return number


def _visits_label(visits: int | None) -> str:
    if visits is None:
        return "Visit counter unavailable"
    return f"{visits:,} visit" + ("" if visits == 1 else "s")


def _texters_label(texters: int | None) -> str:
    if texters is None:
        return ""
    return f"{texters:,} " + ("person has" if texters == 1 else "people have") + " texted Kinnect across all events · "


@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    try:
        visits = await request.app.state.store.increment_visits()
    except Exception:
        log.exception("visit counter failed")
        visits = None
    try:
        texters = await request.app.state.store.count_texters()
    except Exception:
        log.exception("texter counter failed")
        texters = None
    number = request.app.state.settings.linq_number or DEFAULT_NUMBER
    sms_href = f"sms:{number}?&body=START"
    page = (
        PAGE.replace("{{SMS_HREF}}", html.escape(sms_href, quote=True))
        .replace("{{NUMBER_RAW}}", html.escape(number, quote=True))
        .replace("{{NUMBER}}", html.escape(_pretty_number(number)))
        .replace("{{VISITS}}", _visits_label(visits))
        .replace("{{TEXTERS}}", _texters_label(texters))
        .replace("{{QR_SVG}}", QR_SVG)
    )
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@app.get("/qr", response_class=HTMLResponse)
async def qr_page(request: Request) -> HTMLResponse:
    """Just the big QR code and the number, for printing or a projector."""
    number = request.app.state.settings.linq_number or DEFAULT_NUMBER
    page = QR_PAGE.replace("{{QR_SVG}}", QR_SVG).replace("{{NUMBER}}", html.escape(_pretty_number(number)))
    return HTMLResponse(page)


# --- Dashboard: /me/<token>, reached only from the link Kinnect texts ---------------

class PersonRef(BaseModel):
    person_id: str = Field(..., max_length=64)


class MetNote(PersonRef):
    note: str = Field("", max_length=2000)


class Answer(BaseModel):
    request_id: int
    share: bool
    linkedin: str | None = Field(None, max_length=300)


class OwnLinkedIn(BaseModel):
    linkedin: str = Field("", max_length=300)


async def _owner(request: Request, token: str) -> dict:
    """The person whose dashboard this is. 404 for anything that isn't a live link."""
    if not TOKEN_RE.match(token or ""):
        raise HTTPException(status_code=404, detail="This dashboard link isn't valid.")
    try:
        me = await request.app.state.store.get_person_by_token(token)
    except Exception as exc:  # dash_token column missing until schema.sql is re-run
        log.error("dashboard lookup failed: %s", type(exc).__name__)
        me = None
    if not me:
        raise HTTPException(status_code=404, detail="This dashboard link isn't valid.")
    return me


def _limit(request: Request) -> None:
    if not request.app.state.dash_limit.allow(visitor(request)):
        raise HTTPException(status_code=429, detail=SLOW_DOWN)


async def _finished_owner(request: Request, token: str) -> dict:
    me = await _owner(request, token)
    if me.get("step") not in ("ready", "waiting") or not me.get("event_key"):
        raise HTTPException(status_code=409, detail="Finish the questions first: text Kinnect to carry on.")
    return me


async def _in_my_list(request: Request, me: dict, person_id: str) -> dict:
    """Only people in your own list can be noted or asked for a LinkedIn."""
    people, demos, _ = await followups.lineup(request.app.state.store, me)
    other = next((p for p in people + demos if str(p.get("id")) == person_id), None)
    if not other:
        raise HTTPException(status_code=404, detail="That person isn't in your list.")
    return other


def _send_later(request: Request, background: BackgroundTasks, outcome: followups.Outcome) -> None:
    async def run() -> None:
        deliver = _deliverer(request.app)
        for phone, source, text, logged in outcome.deliveries:
            await request.app.state.store.log_turn(phone, "out", logged, source)
            try:
                await deliver(phone, source, text)
            except Exception:
                log.exception("dashboard delivery failed")

    if outcome.deliveries:
        background.add_task(run)


_PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}


@app.get("/organizer", response_class=HTMLResponse)
async def organizer_page() -> HTMLResponse:
    return HTMLResponse(ORG_PAGE.replace("{{EVENT}}", html.escape(featured_event()[1])))


@app.get("/api/organizer")
async def organizer_stats(request: Request, event: str = "") -> JSONResponse:
    """Counts for one event: attendees, matches, top interests and roles. No names."""
    _limit(request)
    store = request.app.state.store
    choice = await resolve_event(store, event[:200] or featured_event()[1])
    if not choice:
        raise HTTPException(status_code=422, detail="Type an event name or a Luma link.")
    rows = await store.event_people(choice.key)
    label = choice.label
    if not rows and choice.suggest_key:  # "Merry Shipmas NYC" with nobody in it: show the event they likely mean
        rows = await store.event_people(choice.suggest_key)
        label = choice.suggest_label or label
    return JSONResponse(organizer.stats(rows, label), headers={"Cache-Control": "no-store"})


@app.get("/me/{token}", response_class=HTMLResponse)
async def dashboard_page(token: str, request: Request) -> HTMLResponse:
    await _owner(request, token)
    return HTMLResponse(DASH_PAGE, headers=_PRIVATE)


@app.get("/api/me/{token}")
async def dashboard_data(token: str, request: Request) -> JSONResponse:
    _limit(request)
    me = await _finished_owner(request, token)
    data = await followups.board(request.app.state.store, request.app.state.llm, me)
    return JSONResponse(data, headers=_PRIVATE)


@app.post("/api/me/{token}/met")
async def dashboard_met(token: str, body: MetNote, request: Request) -> JSONResponse:
    """I met them: save a typed note with a summary and LinkedIn note."""
    _limit(request)
    me = await _finished_owner(request, token)
    other = await _in_my_list(request, me, body.person_id)
    memo = await followups.add_note(request.app.state.store, request.app.state.llm, me, other, body.note.strip())
    return JSONResponse({"memo": {k: memo[k] for k in ("summary", "linkedin_note", "transcript")}}, headers=_PRIVATE)


@app.post("/api/me/{token}/linkedin-request")
async def dashboard_linkedin_request(token: str, body: PersonRef, request: Request, background: BackgroundTasks) -> dict:
    _limit(request)
    me = await _finished_owner(request, token)
    other = await _in_my_list(request, me, body.person_id)
    outcome = await followups.ask_linkedin(request.app.state.store, me, other)
    _send_later(request, background, outcome)
    return {"message": outcome.message}


@app.post("/api/me/{token}/answer")
async def dashboard_answer(token: str, body: Answer, request: Request, background: BackgroundTasks) -> dict:
    _limit(request)
    me = await _owner(request, token)
    rows = await request.app.state.store.linkedin_requests(me["id"])
    req = next((r for r in rows if r["id"] == body.request_id and r["target_id"] == me["id"]), None)
    if not req or req["status"] != "pending":
        raise HTTPException(status_code=404, detail="That request was already answered.")
    link = followups.parse_linkedin(body.linkedin) if body.linkedin else None
    if body.linkedin and not link:
        raise HTTPException(status_code=422, detail="That isn't a LinkedIn profile link (linkedin.com/in/...).")
    outcome = await followups.answer_request(request.app.state.store, me, req, body.share, link)
    _send_later(request, background, outcome)
    return {"message": outcome.message}


@app.post("/api/me/{token}/linkedin")
async def dashboard_own_linkedin(token: str, body: OwnLinkedIn, request: Request) -> dict:
    _limit(request)
    me = await _owner(request, token)
    link = followups.parse_linkedin(body.linkedin) if body.linkedin.strip() else None
    if body.linkedin.strip() and not link:
        raise HTTPException(status_code=422, detail="That isn't a LinkedIn profile link (linkedin.com/in/...).")
    await request.app.state.store.upsert_person({"phone": me["phone"], "linkedin": link})
    return {"linkedin": link or ""}
