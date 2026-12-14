"""Storage: Supabase (PostgREST over HTTP) in production, memory for local runs and tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store(Protocol):
    async def get_person(self, phone: str) -> dict[str, Any] | None: ...
    async def upsert_person(self, row: dict[str, Any]) -> None: ...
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
        existing = self.people.get(row["phone"], {"created_at": _now()})
        self.people[row["phone"]] = {**existing, **row, "updated_at": _now()}

    async def log_turn(self, phone: str, direction: str, text: str, source: str) -> None:
        self.turns.append(
            {
                "phone": phone,
                "direction": direction,
                "text": text,
                "source": source,
                "created_at": _now(),
            }
        )

    async def list_turns(self, limit: int) -> list[dict[str, Any]]:
        return list(reversed(self.turns))[:limit]

    async def increment_visits(self) -> int:
        async with self._lock:
            self.visits += 1
            return self.visits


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
            params={"phone": f"eq.{phone}", "select": "*", "limit": "1"},
            headers=self.headers,
        )
        r.raise_for_status()
        rows = r.json()
        return rows[0] if rows else None

    async def upsert_person(self, row: dict[str, Any]) -> None:
        r = await self.client.post(
            f"{self.rest}/people",
            params={"on_conflict": "phone"},
            json={**row, "updated_at": _now()},
            headers={**self.headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        r.raise_for_status()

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
        r = await self.client.post(
            f"{self.rest}/rpc/increment_visits", json={}, headers=self.headers
        )
        r.raise_for_status()
        return int(r.json())
