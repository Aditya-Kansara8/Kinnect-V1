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


def parse_inbound(event: dict[str, Any]) -> tuple[str, str] | None:
    """Return (sender phone, text) for an inbound message.received event, else None.

    Handles both webhook versions: 2026-02-03 (sender_handle, direction, parts at the
    top of data) and 2025-01-01 (from / from_handle, is_from_me, data.message.parts).
    """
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
    text = " ".join(
        p.get("value", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"
    ).strip()

    if not sender or not text:
        return None
    return sender, text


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
