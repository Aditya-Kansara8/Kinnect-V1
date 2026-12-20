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

from . import linq
from .bots import is_bot_phone
from .brain import handle_message
from .event_match import FEATURED_EVENT
from .config import load_settings
from .demo_bots import demo_bots_enabled, seed_demo_bots
from .llm import LLM
from .ratelimit import RateLimiter
from .redact import redact_turn
from .store import MemoryStore, Store, SupabaseStore

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kinnect")

PAGE = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
QR_PAGE = (Path(__file__).parent / "qr.html").read_text(encoding="utf-8")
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


class BrainOut(BaseModel):
    reply: str
    # Tap-to-send answers for the browser demo (never personal answers).
    suggestions: list[str] = []
    # Which of the six questions the tester is on, e.g. {"step": 2, "total": 6}; null when not in the questionnaire.
    progress: dict[str, int] | None = None
    # Set when a model (Nebius Token Factory, if configured) built this reply.
    model: str | None = None
    latency_ms: int | None = None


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
    session = body.phone if WEB_ID_RE.match(body.phone) else "web-tester"
    result = await handle_message(request.app.state.store, request.app.state.llm, session, body.text, "web")
    if result.followup:
        background.add_task(_run_followup, request.app, result.followup)
    try:
        person = await request.app.state.store.get_person(session)
    except Exception:
        person = None
    step = (person or {}).get("step")
    return BrainOut(
        reply=result.reply, model=result.model, latency_ms=result.latency_ms,
        suggestions=_suggestions(step), progress=_progress(person),
    )


QUESTION_STEPS = ("event", "name", "title", "company", "interests", "wants")


def _progress(person: dict | None) -> dict[str, int] | None:
    """Question number (1-6) the browser tester is answering now."""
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


def _suggestions(step: str | None) -> list[str]:
    """Quick replies for the step the browser tester is on now."""
    if step == "event":
        return [FEATURED_EVENT, "Not sure"]
    if step == "event_confirm":
        return ["Yes", "No"]
    if step == "wants":
        return ["Founders", "ML engineers", "Designers"]
    if step == "waiting":
        return ["Yes", "MATCHES"]
    if step == "ready":
        return ["MATCHES", "RESET"]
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

    parsed = linq.parse_inbound(event)
    if not parsed:
        return JSONResponse({"ok": True, "ignored": True})

    phone, text = parsed
    background.add_task(_reply_by_text, request.app, phone, text)
    return JSONResponse({"ok": True})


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
    return f"{texters:,} " + ("person has" if texters == 1 else "people have") + " texted Kinnect · "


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
