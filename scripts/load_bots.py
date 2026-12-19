"""Load demo bot profiles into the people table for one event.

    python scripts/load_bots.py attendees.csv              # writes to Supabase
    python scripts/load_bots.py attendees.csv --dry-run    # prints, writes nothing

Each CSV row becomes "Bot 1", "Bot 2", ... with phone +1-555-0100, +1-555-0101, ...
Bots are finished profiles at the event (default "Merry Shipmas"), built exactly like a
real signup: the same LLM extraction, profile string and embedding. They match real
people normally. Kinnect never texts a +1-555 number (see app/bots.py), and loading
bots does not send heads-up texts to anyone.

Re-runnable: a bot whose phone already has a finished profile is skipped.

Needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY, plus LLM_API_KEY (and optionally
LLM_BASE_URL, LLM_MODEL, EMBED_MODEL, EMBED_DIM) — the same variables as the app.
Run schema.sql first: it adds the people.name column.

CSV headers (case-insensitive; extra columns are ignored):
  role | title | job            -> part of "what they do"
  company | org | organization  -> part of "what they do"
  building | project            -> part of "what they do"
  interests                     -> interests
  tech | tech_stack | stack     -> interests
  hobbies                       -> interests
  wants | looking_for | want_to_meet  (optional) -> who they want to meet
Any name column is ignored: bots are always named "Bot N". Email, LinkedIn and
other columns are never stored.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.event_match import EVENT_ALIASES  # noqa: E402
from app.events import parse_event  # noqa: E402
from app.llm import LLM, profile_text  # noqa: E402
from app.store import FINISHED_STEPS, MemoryStore, Store, SupabaseStore  # noqa: E402

DEFAULT_EVENT = "Merry Shipmas"
ALIASES = {
    "role": ("role", "title", "job", "job_title", "position"),
    "company": ("company", "org", "organization", "organisation", "employer"),
    "building": ("building", "project", "working_on"),
    "interests": ("interests", "interest"),
    "tech": ("tech", "tech_stack", "stack", "technologies", "skills"),
    "hobbies": ("hobbies", "hobby"),
    "wants": ("wants", "looking_for", "want_to_meet", "wants_to_meet", "who_to_meet"),
}


def bot_phone(i: int) -> str:
    """0 -> +1-555-0100, 14 -> +1-555-0114."""
    return f"+1-555-{100 + i:04d}"


def _field(row: dict[str, str], key: str) -> str:
    norm = {k.strip().lower().replace(" ", "_").replace("-", "_"): (v or "").strip() for k, v in row.items() if k}
    for alias in ALIASES[key]:
        if norm.get(alias):
            return norm[alias]
    return ""


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if any((v or "").strip() for v in r.values())]
    if not rows:
        raise SystemExit(f"{path} has no rows")
    if len(rows) > 900:
        raise SystemExit("Too many rows for the +1-555-0100.. numbering")
    return rows


def answers_for(row: dict[str, str]) -> dict[str, str]:
    role, company = _field(row, "role"), _field(row, "company")
    what = f"{role} at {company}" if role and company else (role or company)
    if _field(row, "building"):
        what = f"{what}, building {_field(row, 'building')}" if what else f"Building {_field(row, 'building')}"
    parts = [_field(row, "interests")]
    if _field(row, "tech"):
        parts.append(f"tech: {_field(row, 'tech')}")
    if _field(row, "hobbies"):
        parts.append(f"hobbies: {_field(row, 'hobbies')}")
    return {"what_they_do": what, "interests": "; ".join(p for p in parts if p), "wants": _field(row, "wants")}


async def load_bots(
    store: Store, llm: LLM, rows: list[dict[str, str]], event: str = DEFAULT_EVENT, dry_run: bool = False
) -> dict[str, int]:
    parsed = parse_event(event)
    if not parsed:
        raise SystemExit(f"Bad event name: {event!r}")
    event_key, event_label, event_link = parsed
    if event_key in EVENT_ALIASES:  # "MerryShipmas", the Luma link, ... -> "Merry Shipmas"
        event_key, event_label = EVENT_ALIASES[event_key]
    added = skipped = no_embedding = 0

    for i, row in enumerate(rows):
        phone, name = bot_phone(i), f"Bot {i + 1}"
        existing = await store.get_person(phone)
        if existing and existing.get("step") in FINISHED_STEPS:
            skipped += 1
            print(f"skip  {name} {phone} (already loaded)")
            continue

        answers = answers_for(row)
        # Same steps as a real signup finishing the questionnaire (app/brain.py).
        title, company = _field(row, "role") or None, _field(row, "company") or None
        profile = await llm.extract_profile({"event": event_label, "title": title or "", "company": company or "", **answers})
        summary = profile_text(profile, title=title, company=company)
        embedding = await llm.embed(summary)
        if embedding is None:
            no_embedding += 1
        record: dict[str, Any] = {
            "phone": phone,
            "name": name,
            "title": title,
            "company": company,
            "source": "sms",  # same pool as real texters
            "step": "ready",
            "event_key": event_key,
            "event_label": event_label,
            "event_link": event_link,
            "what_they_do": answers["what_they_do"],
            "interests_raw": answers["interests"],
            "wants_raw": answers["wants"] or None,
            **profile,
            "profile_text": summary,
            "embedding": embedding,
        }
        print(f"{'would add' if dry_run else 'add  '} {name} {phone}: {summary}")
        if not dry_run:
            await store.upsert_person(record)
        added += 1

    return {"added": added, "skipped": skipped, "no_embedding": no_embedding}


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", type=Path, help="attendees CSV")
    ap.add_argument("--event", default=DEFAULT_EVENT)
    ap.add_argument("--dry-run", action="store_true", help="print what would be loaded, write nothing")
    ap.add_argument("--allow-no-llm", action="store_true", help="load without LLM extraction or embeddings")
    args = ap.parse_args()

    settings = load_settings()
    if not settings.llm_enabled and not args.allow_no_llm:
        raise SystemExit("LLM_API_KEY is not set, so bots would have no embedding. Set it, or pass --allow-no-llm.")
    if not settings.supabase_enabled and not args.dry_run:
        raise SystemExit("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set (or use --dry-run).")

    rows = read_rows(args.csv)
    async with httpx.AsyncClient(timeout=20) as client:
        store: Store = (
            SupabaseStore(settings.supabase_url, settings.supabase_key, client)
            if settings.supabase_enabled
            else MemoryStore()
        )
        result = await load_bots(store, LLM(settings), rows, args.event, args.dry_run)

    verb = "would be added" if args.dry_run else "added"
    print(f"\n{result['added']} rows {verb}, {result['skipped']} already loaded and skipped.")
    if result["no_embedding"]:
        print(f"Warning: {result['no_embedding']} bots have no embedding (vector similarity counts as 0).")


if __name__ == "__main__":
    asyncio.run(main())
