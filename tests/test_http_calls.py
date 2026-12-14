"""Check the exact HTTP requests sent to Linq and Supabase, using a mock transport."""

import asyncio
import json

import httpx

from app import linq
from app.config import Settings
from app.store import SupabaseStore


def run(coro):
    return asyncio.run(coro)


def test_linq_send_request_shape():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(202, json={})

    settings = Settings("tok-123", "+15555550123", "https://api.linqapp.com/api/partner/v3", "", "", "")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await linq.send_text(c, settings, "+14155550100", "hi")

    assert run(go()) is True
    assert seen["url"] == "https://api.linqapp.com/api/partner/v3/messages"
    assert seen["auth"] == "Bearer tok-123"
    assert seen["body"] == {"to": ["+14155550100"], "message": {"parts": [{"type": "text", "value": "hi"}]}}


def test_supabase_requests():
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path, dict(request.url.params), request.headers.get("prefer")))
        if request.url.path.endswith("/rpc/increment_visits"):
            return httpx.Response(200, json=7)
        if request.method == "GET":
            return httpx.Response(200, json=[{"phone": "+1", "status": "joined"}])
        return httpx.Response(201)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            s = SupabaseStore("https://x.supabase.co", "key", c)
            await s.upsert_person({"phone": "+1", "status": "joined"})
            person = await s.get_person("+1")
            visits = await s.increment_visits()
            return person, visits

    person, visits = run(go())
    assert person["status"] == "joined" and visits == 7
    assert calls[0] == ("POST", "/rest/v1/people", {"on_conflict": "phone"}, "resolution=merge-duplicates,return=minimal")
    assert calls[1][2]["phone"] == "eq.+1"
