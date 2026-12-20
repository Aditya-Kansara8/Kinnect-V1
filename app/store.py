"""Storage: Supabase (PostgREST over HTTP) in production, memory for local runs and tests."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol

import httpx

from .bots import is_bot_phone
from .matching import cosine

# Columns a candidate needs for scoring and for the "why" line.
MATCH_FIELDS = (
    "id", "phone", "step", "name", "title", "company",
    "role", "tags", "wants_roles", "what_they_do", "interests_raw", "match_everyone", "source",
)
# Steps of a finished profile. "waiting" = finished, nobody fit yet.
FINISHED_STEPS = ("ready", "waiting")
NOTIFY_MAX_PER_HOUR = 3
PERSON_COLUMNS = (
    "id,phone,step,source,event_key,event_label,event_link,name,title,company,asking,match_everyone,profile_text,"
    "what_they_do,interests_raw,wants_raw,role,tags,wants_roles"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store(Protocol):
    async def get_person(self, phone: str) -> dict[str, Any] | None: ...
    async def upsert_person(self, row: dict[str, Any]) -> None: ...
    async def match_people(self, person_id: str, event: str, limit: int) -> list[dict[str, Any]]: ...
    async def claim_notification(self, person_id: str, matched_person_id: str, max_per_hour: int) -> bool: ...
    async def log_turn(self, phone: str, direction: str, text: str, source: str) -> None: ...
    async def list_turns(self, limit: int) -> list[dict[str, Any]]: ...
    async def increment_visits(self) -> int: ...
    async def known_events(self) -> list[dict[str, Any]]: ...
    async def count_texters(self) -> int: ...
    async def get_match_copy(self, person_id: str) -> dict[str, dict[str, Any]]: ...
    async def save_match_copy(self, rows: list[dict[str, Any]]) -> None: ...


class MemoryStore:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.people: dict[str, dict[str, Any]] = {}
        self.notifications: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []
        self.visits = 0
        # Saved "why" and "Open with" lines: (person_id, matched_person_id) -> row.
        self.match_copy: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    async def get_person(self, phone: str) -> dict[str, Any] | None:
        row = self.people.get(phone)
        return dict(row) if row else None

    async def upsert_person(self, row: dict[str, Any]) -> None:
        existing = self.people.get(row["phone"], {"id": str(uuid.uuid4()), "created_at": _now()})
        self.people[row["phone"]] = {**existing, **row, "updated_at": _now()}

    async def match_people(self, person_id: str, event: str, limit: int) -> list[dict[str, Any]]:
        """Same rules as the SQL function match_people in supabase/schema.sql."""
        me = next((p for p in self.people.values() if p["id"] == person_id), None)
        if not me:
            return []
        out = []
        for p in self.people.values():
            same_event = p.get("event_key") == event  # texters and browser testers share one pool
            if (
                p["id"] != person_id
                and (same_event or p.get("match_everyone"))
                and p.get("step") in FINISHED_STEPS
            ):
                row = {k: p.get(k) for k in MATCH_FIELDS}
                row["similarity"] = cosine(me.get("embedding"), p.get("embedding"))
                out.append(row)
        out.sort(key=lambda r: r["similarity"], reverse=True)
        return out[:limit]

    async def claim_notification(self, person_id: str, matched_person_id: str, max_per_hour: int) -> bool:
        """Same rules as claim_match_notification in supabase/schema.sql."""
        async with self._lock:
            now = self.clock()
            mine = [n for n in self.notifications if n["person_id"] == person_id]
            if any(n["matched_person_id"] == matched_person_id for n in mine):
                return False
            if sum(n["sent_at"] > now - timedelta(hours=1) for n in mine) >= max_per_hour:
                return False
            self.notifications.append(
                {"person_id": person_id, "matched_person_id": matched_person_id, "sent_at": now}
            )
            return True

    async def log_turn(self, phone: str, direction: str, text: str, source: str) -> None:
        self.turns.append(
            {"phone": phone, "direction": direction, "text": text, "source": source, "created_at": _now()}
        )

    async def list_turns(self, limit: int) -> list[dict[str, Any]]:
        return list(reversed(self.turns))[:limit]

    async def increment_visits(self) -> int:
        async with self._lock:
            self.visits += 1
            return self.visits

    async def count_texters(self) -> int:
        """Same as the SQL function count_texters in supabase/schema.sql."""
        return len({
            t["phone"] for t in self.turns
            if t["source"] == "sms" and t["direction"] == "in" and not is_bot_phone(t["phone"])
        })

    async def get_match_copy(self, person_id: str) -> dict[str, dict[str, Any]]:
        return {k[1]: dict(v) for k, v in self.match_copy.items() if k[0] == person_id}

    async def save_match_copy(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            self.match_copy[(r["person_id"], r["matched_person_id"])] = dict(r)

    async def known_events(self) -> list[dict[str, Any]]:
        """Same rows as the SQL function known_events in supabase/schema.sql."""
        from .event_match import EVENT_ALIASES

        rows = [
            {"match_key": alias, "event_key": key, "event_label": label}
            for alias, (key, label) in EVENT_ALIASES.items()
        ]
        labels: dict[str, list[str]] = {}
        for p in self.people.values():
            if p.get("event_key") and p.get("step") and not p.get("match_everyone"):
                labels.setdefault(p["event_key"], []).append(p.get("event_label") or p["event_key"])
        for key, names in labels.items():
            rows.append({"match_key": key, "event_key": key, "event_label": max(set(names), key=names.count)})
        return rows


def _to_pgvector(vec: list[float] | None) -> str | None:
    """PostgREST takes pgvector values as text like "[0.1,0.2]"."""
    if vec is None:
        return None
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


class SupabaseStore:
    def __init__(self, url: str, key: str, client: httpx.AsyncClient) -> None:
        self.rest = f"{url}/rest/v1"
        self.client = client
        self.headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    async def get_person(self, phone: str) -> dict[str, Any] | None:
        r = await self.client.get(
            f"{self.rest}/people",
            # The embedding is large and only needed inside Postgres, so skip it.
            params={"phone": f"eq.{phone}", "select": PERSON_COLUMNS, "limit": "1"},
            headers=self.headers,
        )
        r.raise_for_status()
        rows = r.json()
        return rows[0] if rows else None

    async def upsert_person(self, row: dict[str, Any]) -> None:
        body = dict(row)
        if "embedding" in body:
            body["embedding"] = _to_pgvector(body["embedding"])
        r = await self.client.post(
            f"{self.rest}/people",
            params={"on_conflict": "phone"},
            json={**body, "updated_at": _now()},
            headers={**self.headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        r.raise_for_status()

    async def match_people(self, person_id: str, event: str, limit: int) -> list[dict[str, Any]]:
        r = await self.client.post(
            f"{self.rest}/rpc/match_people",
            json={"person_id": person_id, "event": event, "match_limit": limit},
            headers=self.headers,
        )
        r.raise_for_status()
        return r.json()

    async def claim_notification(self, person_id: str, matched_person_id: str, max_per_hour: int) -> bool:
        r = await self.client.post(
            f"{self.rest}/rpc/claim_match_notification",
            json={
                "p_person_id": person_id,
                "p_matched_person_id": matched_person_id,
                "p_max_per_hour": max_per_hour,
            },
            headers=self.headers,
        )
        r.raise_for_status()
        return r.json() is True

    async def log_turn(self, phone: str, direction: str, text: str, source: str) -> None:
        r = await self.client.post(
            f"{self.rest}/turns",
            json={"phone": phone, "direction": direction, "text": text, "source": source},
            headers={**self.headers, "Prefer": "return=minimal"},
        )
        r.raise_for_status()

    async def list_turns(self, limit: int) -> list[dict[str, Any]]:
        r = await self.client.get(
            f"{self.rest}/turns",
            params={
                "select": "phone,direction,text,source,created_at",
                "order": "created_at.desc",
                "limit": str(limit),
            },
            headers=self.headers,
        )
        r.raise_for_status()
        return r.json()

    async def increment_visits(self) -> int:
        r = await self.client.post(f"{self.rest}/rpc/increment_visits", json={}, headers=self.headers)
        r.raise_for_status()
        return int(r.json())

    async def known_events(self) -> list[dict[str, Any]]:
        r = await self.client.post(f"{self.rest}/rpc/known_events", json={}, headers=self.headers)
        r.raise_for_status()
        return r.json()

    async def count_texters(self) -> int:
        r = await self.client.post(f"{self.rest}/rpc/count_texters", json={}, headers=self.headers)
        r.raise_for_status()
        return int(r.json())

    async def get_match_copy(self, person_id: str) -> dict[str, dict[str, Any]]:
        r = await self.client.get(
            f"{self.rest}/match_copy",
            params={"person_id": f"eq.{person_id}", "select": "matched_person_id,why,opener,sig"},
            headers=self.headers,
        )
        r.raise_for_status()
        return {row["matched_person_id"]: row for row in r.json()}

    async def save_match_copy(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        r = await self.client.post(
            f"{self.rest}/match_copy",
            params={"on_conflict": "person_id,matched_person_id"},
            json=[{**row, "updated_at": _now()} for row in rows],
            headers={**self.headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        r.raise_for_status()
