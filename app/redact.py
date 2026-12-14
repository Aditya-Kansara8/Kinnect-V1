"""Redaction for the public /api/turns log: no phone numbers, no names."""

from __future__ import annotations

import hashlib
import re

PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# "I'm Sam", "my name is Sam Lee", "this is Sam", "name: Sam", "- Sam" sign-off
NAME_RE = re.compile(
    r"\b(i\s*am|i'm|im|i’m|my name is|my name's|this is|name\s*:|it's|it’s|call me)\s+"
    r"([A-Z][\w'’-]*(?:\s+[A-Z][\w'’-]*)?)",
    re.IGNORECASE,
)
SIGNOFF_RE = re.compile(r"([-–—~]\s*)([A-Z][a-z'’-]+(?:\s+[A-Z][a-z'’-]+)?)\s*$")


def user_label(phone: str) -> str:
    """Stable, non-reversible label so turns from one person can be grouped."""
    digest = hashlib.sha256(phone.encode()).hexdigest()[:8]
    return f"user-{digest}"


def _name_sub(m: re.Match[str]) -> str:
    candidate = m.group(2)
    # Only redact when the word looks like a name (capitalised), not "I'm a designer".
    if candidate[:1].isupper():
        return f"{m.group(1)} [name]"
    return m.group(0)


def redact_text(text: str) -> str:
    text = EMAIL_RE.sub("[email]", text)
    text = PHONE_RE.sub("[phone]", text)
    text = NAME_RE.sub(_name_sub, text)
    text = SIGNOFF_RE.sub(lambda m: f"{m.group(1)}[name]", text)
    return text


def redact_turn(turn: dict) -> dict:
    return {
        "user": user_label(str(turn.get("phone", ""))),
        "direction": turn.get("direction"),
        "text": redact_text(str(turn.get("text", ""))),
        "source": turn.get("source"),
        "created_at": turn.get("created_at"),
    }
