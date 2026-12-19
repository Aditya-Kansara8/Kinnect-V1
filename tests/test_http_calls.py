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


def test_supabase_match_rpc_and_vector_format():
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.url.path, json.loads(request.content or b"null")))
        if request.url.path.endswith("/rpc/match_people"):
            return httpx.Response(200, json=[{"id": "x", "role": "investor", "similarity": 0.4}])
        return httpx.Response(201)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            s = SupabaseStore("https://x.supabase.co", "key", c)
            await s.upsert_person({"phone": "+1", "embedding": [0.5, -0.25, 1.0]})
            return await s.match_people("uuid-1", "luma:x", 50)

    rows = run(go())
    assert rows[0]["similarity"] == 0.4
    assert calls[0][1]["embedding"] == "[0.5,-0.25,1]"
    assert calls[1] == ("/rest/v1/rpc/match_people", {"person_id": "uuid-1", "event": "luma:x", "match_limit": 50})


def test_llm_calls_openai_compatible_endpoints():
    from openai import AsyncOpenAI

    from app.llm import LLM

    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        seen.append((request.url.path, body, request.headers["authorization"]))
        if request.url.path.endswith("/chat/completions"):
            content = json.dumps({"role": "Founder", "tags": ["AI", "climate", "saas"], "wants_roles": ["Investors"]})
            return httpx.Response(200, json={
                "id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            })
        return httpx.Response(200, json={
            "object": "list", "model": body["model"], "usage": {"prompt_tokens": 1, "total_tokens": 1},
            "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}],
        })

    settings = Settings("", "", "", "", "", "", llm_api_key="sk-test", llm_base_url="https://llm.example/v1",
                        llm_model="m-chat", embed_model="m-embed", embed_dim=3)
    llm = LLM(settings)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.client = llm.chat_client = AsyncOpenAI(api_key="sk-test", base_url="https://llm.example/v1", http_client=hc)
            return await llm.extract_profile({"what_they_do": "x"}), await llm.embed("Role: founder.")

    profile, vec = run(go())
    assert profile == {"role": "founder", "tags": ["ai", "climate", "saas"], "wants_roles": ["investors"]}
    assert vec == [0.1, 0.2, 0.3]
    assert seen[0][0] == "/v1/chat/completions" and seen[0][1]["model"] == "m-chat"
    assert seen[0][1]["response_format"] == {"type": "json_object"}
    assert seen[1][0] == "/v1/embeddings" and seen[1][1]["model"] == "m-embed"
    assert seen[0][2] == "Bearer sk-test"


def test_nebius_token_factory_builds_matches_and_is_timed():
    from openai import AsyncOpenAI

    from app.config import NEBIUS_BASE_URL
    from app.llm import LLM, answered_by, track_model_calls

    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        seen.append((str(request.url), body, request.headers["authorization"]))
        content = json.dumps({"role": "Founder", "tags": ["AI", "climate", "saas"], "wants_roles": ["Investors"]})
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    settings = Settings("", "", "", "", "", "", nebius_api_key="nb-test",
                        nebius_model_id="Qwen/Qwen3-30B-A3B-Instruct-2507")
    llm = LLM(settings)
    assert NEBIUS_BASE_URL == "https://api.tokenfactory.nebius.com/v1"
    assert str(llm.chat_client.base_url) == NEBIUS_BASE_URL + "/"
    assert llm.client is None  # no LLM_API_KEY: no embeddings

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.chat_client = AsyncOpenAI(api_key="nb-test", base_url=NEBIUS_BASE_URL, http_client=hc)
            calls, _ = track_model_calls()
            profile = await llm.extract_profile({"title": "Founder"})
            return profile, calls, await llm.embed("Role: founder.")

    profile, calls, vec = run(go())
    assert profile["role"] == "founder"
    assert vec is None
    url, body, auth = seen[0]
    assert url == "https://api.tokenfactory.nebius.com/v1/chat/completions"
    assert body["model"] == "Qwen/Qwen3-30B-A3B-Instruct-2507" and auth == "Bearer nb-test"
    model, ms = answered_by(calls)
    assert model == "Qwen/Qwen3-30B-A3B-Instruct-2507" and isinstance(ms, int) and ms >= 0


def test_nebius_settings_from_env(monkeypatch):
    from app.config import load_settings

    monkeypatch.setenv("NEBIUS_API_KEY", "nb-test")
    monkeypatch.delenv("NEBIUS_MODEL_ID", raising=False)
    s = load_settings()
    assert s.nebius_enabled and s.llm_enabled
    assert s.nebius_model_id == "Qwen/Qwen3-30B-A3B-Instruct-2507"
    monkeypatch.setenv("NEBIUS_MODEL_ID", "other/model")
    assert load_settings().nebius_model_id == "other/model"


def test_embedding_with_wrong_dim_is_dropped():
    from app.llm import LLM

    class Emb:
        class embeddings:
            @staticmethod
            async def create(**_):
                class R:
                    data = [type("D", (), {"embedding": [0.1, 0.2]})()]
                return R()

    llm = LLM(Settings("", "", "", "", "", "", embed_dim=1536))
    llm.client = Emb()
    assert run(llm.embed("x")) is None


def test_supabase_claim_notification_rpc():
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=len(calls) == 1)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            s = SupabaseStore("https://x.supabase.co", "key", c)
            return await s.claim_notification("a", "b", 3), await s.claim_notification("a", "b", 3)

    assert run(go()) == (True, False)
    assert calls[0] == ("/rest/v1/rpc/claim_match_notification",
                        {"p_person_id": "a", "p_matched_person_id": "b", "p_max_per_hour": 3})
