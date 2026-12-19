"""Turn "lu.ma/abc", "https://luma.com/abc?tk=1" or "AI Builders Night" into one event key."""

from __future__ import annotations

import re

LUMA_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:lu\.ma|luma\.com)/([A-Za-z0-9_-]+)", re.IGNORECASE
)
URL_RE = re.compile(r"(https?://[^\s<>\"]+|www\.[^\s<>\"]+)", re.IGNORECASE)


def parse_event(text: str) -> tuple[str, str, str | None] | None:
    """Return (event_key, label, link) or None when there is nothing usable."""
    text = text.strip()
    m = LUMA_RE.search(text)
    if m:
        slug = m.group(1)
        if slug.lower() not in {"event", "home", "discover", "calendar", "signin", "user"}:
            link = f"https://lu.ma/{slug}"
            return f"luma:{slug.lower()}", f"lu.ma/{slug}", link
    url = URL_RE.search(text)
    if url:
        link = url.group(1).rstrip(".,;:!?)")
        if not link.lower().startswith("http"):
            link = "https://" + link
        bare = re.sub(r"^https?://(www\.)?", "", link, flags=re.IGNORECASE).split("?")[0].rstrip("/")
        return f"url:{bare.lower()}", bare, link
    name = re.sub(r"\s+", " ", text)[:120].strip(" .,!?:;-")
    # Spaces and punctuation don't matter: "Merry Shipmas" == "MerryShipmas" == "merry-shipmas!".
    key = re.sub(r"[^a-z0-9]+", "", name.lower())
    if not key:
        return None
    return f"name:{key}", name, None
