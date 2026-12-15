"""Storage: Supabase (PostgREST over HTTP) in production, memory for local runs and tests."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from .matching import cosine

# Columns a candidate needs for scoring and for the "why" line.
MATCH_FIELDS = ("id", "role", "tags", "wants_roles", "what_they_do", "interests_raw")
PERSON_COLUMNS = (
    "id,phone,step,source,event_key,event_label,event_link,"
    "what_they_do,interests_raw,wants_raw,role,tags,wants_roles"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store(Protocol):
    async def get_person(self, phone: str) -> dict[str, Any] | None: ...
    async def upsert_person(self, row: dict[str, Any]) -> None: ...
    async def match_people(self, person_id: str, event: str, limit: int) -> list[dict[str, Any]]: ...
    async def log_turn(self, phone: str, direction: str, text: str, source: str) -> None: ...
    async def list_turns(self, limit: int) -> list[dict[str, Any]]: ...
    async def increment_visits(self) -> int: ...


class MemoryStore:
    def __init__(self) -> None:
        self.people: dict[str, dict[str, Any]] = {}
        self.turns: list[dict[str, Any]] = []
        self.visits = 0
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
            if (
                p["id"] != person_id
                and p.get("event_key") == event
                and p.get("source") == me.get("source")
                and p.get("step") == "ready"
            ):
                row = {k: p.get(k) for k in MATCH_FIELDS}
                row["similarity"] = cosine(me.get("embedding"), p.get("embedding"))
                out.append(row)
        out.sort(key=lambda r: r["similarity"], reverse=True)
        return out[:limit]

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
