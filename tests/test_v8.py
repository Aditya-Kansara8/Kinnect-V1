"""v8: "Open with" lines, saved match lines, and the browser request limit."""

import asyncio
import json

import httpx

from app import brain
from app.ratelimit import RateLimiter
from tests.test_app import client, onboard, web  # noqa: F401 (fixture)


def test_every_match_gets_an_open_with_line(client):
    onboard(client, "web-inv801", "lu.ma/v8", "climate vc partner", name="Priya")
    onboard(client, "web-fnd801", "lu.ma/v8", "founder building climate software")
    lines = web(client, "web-fnd801", "yes").splitlines()
    assert lines[1] == "1. Priya, Climate vc partner at Acme: why-investor"
    assert lines[2] == '   Open with: "open-investor"'
    assert '"Open with" line' in lines[-1]  # How to meet points at it


def test_match_lines_are_saved_and_reused(client):
    llm = client.app_state.llm
    onboard(client, "web-inv802", "lu.ma/v8b", "climate vc partner", name="Priya")
    onboard(client, "web-fnd802", "lu.ma/v8b", "founder building climate software")
    web(client, "web-fnd802", "yes")
    first = llm.copy_calls
    web(client, "web-fnd802", "MATCHES")
    assert llm.copy_calls == first  # nothing rewritten: instant repeat list
    assert len(client.app_state.store.match_copy) == 1


def test_changed_profile_gets_new_lines(client):
    llm = client.app_state.llm
    onboard(client, "web-inv803", "lu.ma/v8c", "climate vc partner", name="Priya")
    onboard(client, "web-fnd803", "lu.ma/v8c", "founder building climate software")
    web(client, "web-fnd803", "yes")
    before = llm.copy_calls
    store = client.app_state.store
    store.people["web-inv803"]["tags"] = ["climate", "chess", "ai"]
    web(client, "web-fnd803", "MATCHES")
    assert llm.copy_calls == before + 1


def test_fallback_lines_are_not_saved():
    from app.store import MemoryStore

    class DownLLM:
        async def match_copy(self, me, matches):
            return [("plain why", "plain opener", False) for _ in matches]

    store = MemoryStore()
    out = asyncio.run(brain._match_copy(store, DownLLM(), {"id": "me"}, [{"id": "a"}]))
    assert out == [("plain why", "plain opener")]
    assert store.match_copy == {}


def test_broken_cache_never_breaks_the_list():
    class BrokenStore:
        async def get_match_copy(self, person_id):
            raise httpx.HTTPError("no table yet")

        async def save_match_copy(self, rows):
            raise httpx.HTTPError("no table yet")

    class OkLLM:
        async def match_copy(self, me, matches):
            return [("why", "opener", True) for _ in matches]

    out = asyncio.run(brain._match_copy(BrokenStore(), OkLLM(), {"id": "me"}, [{"id": "a"}, {"id": "b"}]))
    assert out == [("why", "opener"), ("why", "opener")]


def test_model_writes_why_and_opener_in_one_call():
    from openai import AsyncOpenAI

    from app.config import Settings
    from app.llm import LLM

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        content = json.dumps({"matches": [{"why": "You both work on RAG.", "opener": '"Which retriever are you using?"'}]})
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    llm = LLM(Settings("", "", "", "", "", "", nebius_api_key="nb"))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.chat_client = AsyncOpenAI(api_key="nb", base_url="https://x.example/v1", http_client=hc)
            return await llm.match_copy({"tags": ["rag"]}, [{"tags": ["rag"]}])

    assert asyncio.run(go()) == [("You both work on RAG.", "Which retriever are you using?", True)]


def test_fallback_opener_uses_what_they_share():
    from app.llm import fallback_opener

    assert fallback_opener({"tags": ["chess", "rag"]}, {"tags": ["rag"]}) == "What are you working on in rag right now?"
    assert fallback_opener({"tags": []}, {"tags": ["climbing"]}) == "How did you get into climbing?"
    assert fallback_opener({}, {"company": "Ledgerly"}) == "What are you building at Ledgerly?"


def test_rate_limiter_counts_per_visitor_per_minute():
    now = [0.0]
    rl = RateLimiter(2, clock=lambda: now[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    assert rl.allow("b")
    now[0] = 61
    assert rl.allow("a")


def test_browser_tester_is_rate_limited(client):
    client.app_state.brain_limit = RateLimiter(3)
    codes = [client.post("/api/brain", json={"text": "hi", "phone": "web-limit01"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = client.post("/api/brain", json={"text": "hi", "phone": "web-limit01"})
    assert "very fast" in r.json()["detail"]
