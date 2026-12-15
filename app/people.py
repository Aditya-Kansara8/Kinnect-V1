"""Name, title and company: cleaning what people type, and how a person is shown in texts."""

from __future__ import annotations

import re
from typing import Any

from .bots import is_bot_phone

ACRONYMS = {"ai", "ml", "vc", "ux", "ui", "pm", "ceo", "cto", "cfo", "coo", "cmo", "vp", "hr", "gtm", "qa", "llm"}

# Phone numbers and emails never make it into a name, title or company.
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{5,}\d")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_NAME_PREFIX_RE = re.compile(
    r"^(?:(?:hi|hey|hello)[\s,!.]*)?(?:i'?m|i’m|i am|my name is|my name's|it'?s|it’s|this is|call me|name\s*:)\s*",
    re.IGNORECASE,
)
_TITLE_PREFIX_RE = re.compile(
    r"^(?:i'?m|i’m|i am|i work as|i'?m working as|currently|my title is|title\s*:)\s+(?:an?\s+)?", re.IGNORECASE
)
_COMPANY_PREFIX_RE = re.compile(
    r"^(?:i work at|i'?m at|i’m at|i am at|at|@|working at|currently at|company\s*:|i work for|for)\s+", re.IGNORECASE
)


def _scrub(text: str) -> str:
    text = _URL_RE.sub(" ", text or "")
    text = _EMAIL_RE.sub(" ", text)
    text = _PHONE_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" .,!?;:-")


def clean_name(text: str) -> str | None:
    t = _NAME_PREFIX_RE.sub("", _scrub(text))
    t = re.sub(r"[^\w\s'’.-]", "", t)
    t = " ".join(t.split()[:4])[:60].strip(" .-")
    if not t or not re.search(r"[A-Za-zÀ-ÿ]", t):
        return None
    return t


def clean_title(text: str) -> str | None:
    t = _TITLE_PREFIX_RE.sub("", _scrub(text))[:80].strip()
    return (t[:1].upper() + t[1:]) if t else None


def clean_company(text: str) -> str | None:
    t = _COMPANY_PREFIX_RE.sub("", _scrub(text))[:80].strip()
    return (t[:1].upper() + t[1:]) if t else None


def first_name(name: str | None) -> str | None:
    if not name or not name.strip():
        return None
    token = name.strip().split()[0]
    return token[:1].upper() + token[1:]


def display_role(role: str, phone: str | None = None) -> str:
    """Role as shown for someone with no title (signed up before titles existed).
    Demo bots get a "(demo)" tag so nobody mistakes one for a real person."""
    words = [w.upper() if w.lower() in ACRONYMS else w for w in (role or "").strip().split()]
    text = " ".join(words) or "Fellow attendee"
    text = text[:1].upper() + text[1:]
    return f"{text} (demo)" if is_bot_phone(phone) else text


def describe(person: dict[str, Any]) -> str:
    """'Priya, ML Engineer at Ledgerly'. Never includes a phone number.

    Falls back to the role for people without a title. Bots show their full
    "Bot N" name and a "(demo)" tag.
    """
    phone = person.get("phone")
    bot = is_bot_phone(phone)
    title, company = person.get("title"), person.get("company")
    if title:
        who = f"{title} at {company}" if company else title
    else:
        who = display_role(person.get("role") or "")
    name = (person.get("name") or "").strip() if bot else first_name(person.get("name"))
    out = f"{name}, {who}" if name else who
    return f"{out} (demo)" if bot else out
