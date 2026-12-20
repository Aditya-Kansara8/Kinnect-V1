"""Linq Partner API v3: parse inbound webhooks, verify signatures, send replies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
import uuid
from typing import Any

import httpx

from .bots import is_bot_phone
from .config import Settings

log = logging.getLogger("kinnect.linq")


def verify_signature(secret: str, body: bytes, headers: dict[str, str]) -> bool:
    """Standard Webhooks check: HMAC-SHA256 over '{id}.{timestamp}.{body}'."""
    msg_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    signature = headers.get("webhook-signature", "")
    if not (msg_id and timestamp and signature):
        return False
    try:
        if abs(time.time() - int(timestamp)) > 300:
            return False
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except ValueError:
        return False
    signed = f"{msg_id}.{timestamp}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    return any(
        sig.startswith("v1,") and hmac.compare_digest(expected, sig[3:])
        for sig in signature.split(" ")
    )


AUDIO_EXTENSIONS = (".m4a", ".mp3", ".wav", ".aac", ".caf", ".amr", ".ogg", ".oga", ".opus", ".webm", ".mp4")


def _sender_and_parts(event: dict[str, Any]) -> tuple[str, list[dict[str, Any]]] | None:
    """Handles both webhook versions: 2026-02-03 (sender_handle, direction, parts at the
    top of data) and 2025-01-01 (from / from_handle, is_from_me, data.message.parts)."""
    if event.get("event_type") != "message.received":
        return None
    data = event.get("data") or {}
    if data.get("direction") == "outbound" or data.get("is_from_me") is True:
        return None
    sender = (
        (data.get("sender_handle") or {}).get("handle")
        or (data.get("from_handle") or {}).get("handle")
        or data.get("from")
    )
    parts = data.get("parts")
    if parts is None:
        parts = (data.get("message") or {}).get("parts") or []
    if not sender:
        return None
    return sender, [p for p in parts if isinstance(p, dict)]


def _audio(part: dict[str, Any]) -> dict[str, str] | None:
    """A voice memo or audio attachment: {"url", "mime_type", "filename"}, else None.
    Inbound media arrives as a part with a url on Linq's CDN and a mime_type."""
    value = part.get("value") if isinstance(part.get("value"), dict) else {}
    url = part.get("url") or value.get("url") or ""
    mime = (part.get("mime_type") or value.get("mime_type") or "").lower()
    name = part.get("filename") or value.get("filename") or url.split("?")[0].rsplit("/", 1)[-1]
    if not url:
        return None
    if mime.startswith("audio/") or part.get("type") in ("voice_memo", "audio") or name.lower().endswith(AUDIO_EXTENSIONS):
        return {"url": url, "mime_type": mime, "filename": name or "voice.m4a"}
    return None


def parse_message(event: dict[str, Any]) -> tuple[str, str, list[dict[str, str]]] | None:
    """(sender phone, text, audio parts) for an inbound message, else None."""
    found = _sender_and_parts(event)
    if not found:
        return None
    sender, parts = found
    text = " ".join(p.get("value", "") for p in parts if p.get("type") == "text" and isinstance(p.get("value"), str)).strip()
    audio = [a for a in (_audio(p) for p in parts if p.get("type") != "text") if a]
    for p in parts:
        if p.get("type") != "text":
            # Logged so the first real voice memo shows its exact shape (never the URL).
            log.info("Linq media part: type=%s mime=%s keys=%s", p.get("type"), p.get("mime_type"), sorted(p))
    if not text and not audio:
        return None
    return sender, text, audio


def parse_inbound(event: dict[str, Any]) -> tuple[str, str] | None:
    """Return (sender phone, text) for an inbound text message, else None."""
    found = parse_message(event)
    if not found or not found[1]:
        return None
    return found[0], found[1]


async def download(client: httpx.AsyncClient, settings: Settings, url: str, max_bytes: int) -> bytes | None:
    """Fetch inbound media. The URL is presigned; if Linq wants auth, retry with the token."""
    for headers in ({}, {"Authorization": f"Bearer {settings.linq_api_token}"} if settings.linq_api_token else None):
        if headers is None:
            break
        try:
            r = await client.get(url, headers=headers, timeout=20, follow_redirects=True)
        except httpx.HTTPError as exc:
            log.error("media download failed: %s", type(exc).__name__)
            return None
        if r.status_code in (401, 403):
            continue
        if r.status_code >= 400:
            log.error("media download failed: HTTP %s", r.status_code)
            return None
        if len(r.content) > max_bytes:
            log.error("media too large: %d bytes", len(r.content))
            return None
        return r.content
    return None


async def send_text(client: httpx.AsyncClient, settings: Settings, to: str, text: str) -> bool:
    """POST /v3/messages. The request has no `from`: Linq reuses the existing chat,
    so the reply goes out on the same line the person texted (LINQ_NUMBER)."""
    if is_bot_phone(to):
        log.info("Not texting a +1-555 demo bot")
        return False
    if not settings.linq_enabled:
        log.warning("LINQ_API_TOKEN is not set; reply not sent")
        return False
    body: dict[str, Any] = {
        "to": [to],
        "message": {"parts": [{"type": "text", "value": text}]},
    }
    try:
        r = await client.post(
            f"{settings.linq_api_base}/messages",
            json=body,
            headers={
                "Authorization": f"Bearer {settings.linq_api_token}",
                "Idempotency-Key": str(uuid.uuid4()),
            },
            timeout=15,
        )
    except httpx.HTTPError as exc:
        log.error("Linq send failed: %s", type(exc).__name__)
        return False
    if r.status_code >= 400:
        log.error("Linq send failed: HTTP %s %s", r.status_code, r.text[:300])
        return False
    return True
