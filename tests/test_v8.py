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
    assert any('"Open with" line' in line for line in lines if line.startswith("How to meet"))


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


# --- Part 2: LinkedIn question, follow-ups, dashboard, voice ------------------------

from app import followups, linq  # noqa: E402
from app.brain import ASK_INTERESTS, ASK_LINKEDIN, ASK_LINKEDIN_AGAIN  # noqa: E402
from tests.test_app import signed, text_in  # noqa: E402


def finish_sms(client, phone, title, name, linkedin="skip", event="lu.ma/v8t"):
    for t in ("hi", event, name, title, "Acme", linkedin, "climate", "people"):
        text_in(client, phone, t)


def texts_to(client, phone):
    return [t for p, t in client.sent if p == phone]


def token_of(client, phone):
    return client.app_state.store.people[phone]["dash_token"]


def test_linkedin_question_is_optional_and_normalised(client):
    for t in ("hi", "lu.ma/li", "Sam", "founder building climate software", "Acme"):
        reply = web(client, "web-li0001", t)
    assert reply == ASK_LINKEDIN
    assert web(client, "web-li0001", "my site is example.com") == ASK_LINKEDIN_AGAIN
    assert web(client, "web-li0001", "https://linkedin.com/in/sam-lee-42/?utm=x") == ASK_INTERESTS
    row = client.app_state.store.people["web-li0001"]
    assert row["linkedin"] == "https://www.linkedin.com/in/sam-lee-42"
    logged = [t["text"] for t in client.app_state.store.turns if t["phone"] == "web-li0001"]
    assert "[linkedin]" in logged and not any("sam-lee-42" in t for t in logged)
    for t in ("hi", "lu.ma/li", "Ana", "product designer", "Studio"):
        web(client, "web-li0002", t)
    assert web(client, "web-li0002", "Skip") == ASK_INTERESTS
    assert client.app_state.store.people["web-li0002"]["linkedin"] is None


def test_list_ends_with_follow_up_help_and_private_dashboard_link(client):
    onboard(client, "web-dash001", "lu.ma/dash", "climate vc partner", name="Priya")
    onboard(client, "web-dash002", "lu.ma/dash", "founder building climate software")
    lines = web(client, "web-dash002", "yes").splitlines()
    assert lines[-2] == brain.FOLLOW_UP_HELP
    token = token_of(client, "web-dash002")
    assert lines[-1].endswith(f"https://kinnect-itvg.onrender.com/me/{token}")
    assert web(client, "web-dash002", "DASHBOARD").endswith(f"/me/{token}")
    # The link is a secret: the public turns log never shows it.
    public = client.get("/api/turns").json()["turns"]
    assert not any(token in t["text"] for t in public)
    assert any("[dashboard link]" in t["text"] for t in public)


def test_met_by_number_or_name_saves_a_private_note(client):
    onboard(client, "web-met001", "lu.ma/met", "climate vc partner", name="Priya Shah")
    onboard(client, "web-met002", "lu.ma/met", "founder building climate software")
    web(client, "web-met002", "yes")
    reply = web(client, "web-met002", "MET 1: we talked about carbon accounting")
    assert reply.splitlines()[:2] == ["Saved: you met Priya.", "summary: we talked about carbon accounting"]
    assert "Hi Priya, great meeting you at lu.ma/met!" in reply and "LINKEDIN 1" in reply
    assert web(client, "web-met002", "met priya - grabbed coffee").startswith("Saved: you met Priya.")
    memos = client.app_state.store.memos
    assert len(memos) == 1 and next(iter(memos.values()))["transcript"] == "grabbed coffee"
    assert web(client, "web-met002", "MET Zed: hi").startswith("I couldn't find \"Zed\"")
    logged = " ".join(t["text"] for t in client.app_state.store.turns)
    assert "carbon accounting" not in logged and "MET [note]" in logged


def test_linkedin_request_needs_a_yes(client):
    finish_sms(client, "+14155550801", "climate vc partner", "Priya Shah", linkedin="linkedin.com/in/priya-s")
    finish_sms(client, "+14155550802", "founder building climate software", "Grace")
    text_in(client, "+14155550802", "yes")
    text_in(client, "+14155550802", "LINKEDIN 1")
    assert texts_to(client, "+14155550802")[-1].startswith("Asked Priya for their LinkedIn.")
    ask = texts_to(client, "+14155550801")[-1]
    assert ask.startswith("Grace, Founder building climate software at Acme matched with you at lu.ma/v8t")
    assert "Reply YES to share it, or NO" in ask and "+1" not in ask
    text_in(client, "+14155550801", "yes")
    assert texts_to(client, "+14155550801")[-1] == "Shared your LinkedIn with Grace."
    assert texts_to(client, "+14155550802")[-1] == (
        "Priya, Climate vc partner at Acme shared their LinkedIn with you: https://www.linkedin.com/in/priya-s"
    )
    text_in(client, "+14155550802", "LINKEDIN Priya")
    assert texts_to(client, "+14155550802")[-1] == "Priya already shared their LinkedIn: https://www.linkedin.com/in/priya-s"
    logged = " ".join(t["text"] for t in client.app_state.store.turns)
    assert "priya-s" not in logged


def test_no_linkedin_on_file_asks_for_the_link_and_no_means_no(client):
    finish_sms(client, "+14155550811", "climate vc partner", "Priya")
    finish_sms(client, "+14155550812", "founder building climate software", "Grace")
    finish_sms(client, "+14155550813", "ml engineer at a startup", "Ravi")
    text_in(client, "+14155550812", "LINKEDIN Priya")
    assert "Reply with your LinkedIn link to share it" in texts_to(client, "+14155550811")[-1]
    text_in(client, "+14155550811", "yes")
    assert texts_to(client, "+14155550811")[-1] == followups.NEED_LINK
    text_in(client, "+14155550811", "sure: linkedin.com/in/priya-x")
    assert texts_to(client, "+14155550811")[-1] == "Shared your LinkedIn with Grace."
    assert client.app_state.store.people["+14155550811"]["linkedin"] == "https://www.linkedin.com/in/priya-x"
    # Ravi asks too; Priya says no. Ravi is never told.
    text_in(client, "+14155550813", "LINKEDIN Priya")
    sent_to_ravi = len(texts_to(client, "+14155550813"))
    text_in(client, "+14155550811", "no")
    assert texts_to(client, "+14155550811")[-1] == followups.DECLINED
    assert len(texts_to(client, "+14155550813")) == sent_to_ravi
    text_in(client, "+14155550813", "LINKEDIN Priya")
    assert texts_to(client, "+14155550813")[-1].startswith("You already asked Priya.")


def test_linkedin_requests_are_limited_per_hour():
    from app.store import MemoryStore

    store = MemoryStore()
    results = [asyncio.run(store.request_linkedin("me", f"t{i}", 5)) for i in range(6)]
    assert results == ["ok"] * 5 + ["limit"]
    assert asyncio.run(store.request_linkedin("me", "t0", 5)) == "duplicate"


def test_demo_profiles_have_no_linkedin_to_ask_for(client):
    store = client.app_state.store
    store.people["+1-555-0113"] = {
        "id": "bot-13", "phone": "+1-555-0113", "name": "Bot 13", "title": "Climate VC partner", "company": "Briefcase",
        "source": "sms", "step": "ready", "event_key": "luma:demo", "event_label": "lu.ma/demo",
        "role": "investor", "tags": ["climate"], "wants_roles": ["founder"], "match_everyone": False,
    }
    onboard(client, "web-demo-li", "lu.ma/demo", "founder building climate software")
    assert web(client, "web-demo-li", "LINKEDIN 1") == "Bot 13 is a demo profile, so there's no LinkedIn to ask for."
    assert "(Demo profile: this shows how notes work.)" in web(client, "web-demo-li", "MET Bot 13: chess")


def test_dashboard_shows_people_without_phone_numbers(client):
    finish_sms(client, "+14155550821", "climate vc partner", "Priya Shah", linkedin="linkedin.com/in/priya-s")
    finish_sms(client, "+14155550822", "founder building climate software", "Grace")
    text_in(client, "+14155550822", "DASHBOARD")
    token = token_of(client, "+14155550822")
    page = client.get(f"/me/{token}")
    assert page.status_code == 200 and "Text Kinnect" in page.text and page.headers["referrer-policy"] == "no-referrer"
    assert client.get("/me/not-a-real-token-123456").status_code == 404
    data = client.get(f"/api/me/{token}").json()
    raw = json.dumps(data)
    assert "+1415" not in raw and "priya-s" not in raw  # no numbers, no unshared LinkedIn
    assert data["me"]["name"] == "Grace" and data["voice"] is True
    priya = data["people"][0]
    assert (priya["n"], priya["name"], priya["why"], priya["opener"]) == (1, "Priya", "why-investor", "open-investor")
    assert priya["linkedin"] == {"status": "none"} and priya["met"] is False


def test_dashboard_notes_requests_and_answers(client):
    finish_sms(client, "+14155550831", "climate vc partner", "Priya Shah")
    finish_sms(client, "+14155550832", "founder building climate software", "Grace")
    text_in(client, "+14155550832", "DASHBOARD")
    text_in(client, "+14155550831", "DASHBOARD")
    grace, priya_t = token_of(client, "+14155550832"), token_of(client, "+14155550831")
    pid = client.get(f"/api/me/{grace}").json()["people"][0]["id"]

    # Typed note, then a voice note (the fake model "transcribes" the bytes).
    r = client.post(f"/api/me/{grace}/met", data={"person_id": pid, "note": "evals"})
    assert r.json()["memo"]["summary"] == "summary: evals"
    r = client.post(f"/api/me/{grace}/met", data={"person_id": pid},
                    files={"audio": ("note.webm", b"we talked about evals", "audio/webm")})
    assert r.json()["memo"]["transcript"] == "we talked about evals"
    assert client.get(f"/api/me/{grace}").json()["met"][0]["linkedin_note"].startswith("Hi Priya")

    # Ask for Priya's LinkedIn from the dashboard; she answers on hers with a link.
    assert client.post(f"/api/me/{grace}/linkedin-request", json={"person_id": pid}).json()["message"].startswith("Asked Priya")
    incoming = client.get(f"/api/me/{priya_t}").json()["incoming"]
    assert incoming == [{"id": incoming[0]["id"], "from": "Grace, Founder building climate software at Acme"}]
    bad = client.post(f"/api/me/{priya_t}/answer", json={"request_id": incoming[0]["id"], "share": True, "linkedin": "nope"})
    assert bad.status_code == 422
    ok = client.post(f"/api/me/{priya_t}/answer",
                     json={"request_id": incoming[0]["id"], "share": True, "linkedin": "linkedin.com/in/priya-d"})
    assert ok.json()["message"] == "Shared your LinkedIn with Grace."
    assert client.get(f"/api/me/{grace}").json()["people"][0]["linkedin"] == {
        "status": "shared", "url": "https://www.linkedin.com/in/priya-d"}
    # Someone outside your list can't be noted or asked.
    assert client.post(f"/api/me/{grace}/linkedin-request", json={"person_id": "nobody"}).status_code == 404
    assert client.post(f"/api/me/{grace}/linkedin", json={"linkedin": "example.com"}).status_code == 422
    assert client.post(f"/api/me/{grace}/linkedin", json={"linkedin": "linkedin.com/in/grace"}).json() == {
        "linkedin": "https://www.linkedin.com/in/grace"}


def test_dashboard_chat_talks_as_that_person(client):
    finish_sms(client, "+14155550841", "climate vc partner", "Priya")
    finish_sms(client, "+14155550842", "founder building climate software", "Grace")
    text_in(client, "+14155550842", "DASHBOARD")
    token = token_of(client, "+14155550842")
    sent = len(client.sent)
    r = client.post("/api/brain", json={"text": "MATCHES", "token": token}).json()
    assert r["reply"].startswith("Your match at lu.ma/v8t:")
    assert len(client.sent) == sent  # shown in the browser, not texted
    assert client.post("/api/brain", json={"text": "hi", "token": "bad-token-0000000000"}).status_code == 404


def test_imessage_voice_memo_is_transcribed_and_answered(client, monkeypatch):
    async def fake_download(_c, _s, url, max_bytes):
        return b"MATCHES" if url == "https://cdn.linqapp.com/v/1.m4a" else None

    monkeypatch.setattr(linq, "download", fake_download)
    finish_sms(client, "+14155550851", "climate vc partner", "Priya")
    finish_sms(client, "+14155550852", "founder building climate software", "Grace")
    for url, n in (("https://cdn.linqapp.com/v/1.m4a", 1), ("https://cdn.linqapp.com/v/2.caf", 2)):
        body = {"event_type": "message.received", "event_id": f"voice-{n}", "data": {
            "direction": "inbound", "sender_handle": {"handle": "+14155550852"},
            "parts": [{"type": "media", "url": url, "mime_type": "audio/x-m4a"}]}}
        raw, headers = signed(body, f"voice-{n}")
        assert client.post("/incoming", content=raw, headers=headers).status_code == 200
        if n == 1:
            assert texts_to(client, "+14155550852")[-1].startswith("Your match at lu.ma/v8t:")
    assert texts_to(client, "+14155550852")[-1].startswith("I couldn't listen to that voice memo.")


def test_parse_message_finds_audio_parts():
    event = {"event_type": "message.received", "data": {"direction": "inbound", "sender_handle": {"handle": "+1"},
             "parts": [{"type": "media", "url": "https://cdn.linqapp.com/a/memo.caf?sig=1", "mime_type": "audio/x-caf"},
                       {"type": "media", "url": "https://cdn.linqapp.com/a/pic.jpg", "mime_type": "image/jpeg"}]}}
    assert linq.parse_message(event) == ("+1", "", [{
        "url": "https://cdn.linqapp.com/a/memo.caf?sig=1", "mime_type": "audio/x-caf", "filename": "memo.caf"}])
    assert linq.parse_inbound(event) is None  # no text: the old text-only path ignores it


def test_supabase_store_works_before_schema_is_rerun():
    from app.store import SupabaseStore

    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, dict(request.url.params), request.content))
        if request.method == "GET" and "linkedin" in request.url.params.get("select", ""):
            return httpx.Response(400, json={"message": "column people.linkedin does not exist"})
        if request.method == "POST" and b"linkedin" in request.content:
            return httpx.Response(400, json={"message": "Could not find the 'linkedin' column"})
        if request.method == "GET":
            return httpx.Response(200, json=[{"phone": "+1", "step": "linkedin"}])
        return httpx.Response(201)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            store = SupabaseStore("https://x.supabase.co", "k", hc)
            row = await store.get_person("+1")
            await store.upsert_person({"phone": "+1", "linkedin": None, "step": "interests"})
            return row

    assert asyncio.run(go()) == {"phone": "+1", "step": "linkedin"}
    assert json.loads(seen[-1][2])["step"] == "interests" and "linkedin" not in json.loads(seen[-1][2])


def test_memo_copy_from_the_model_and_its_fallback():
    from openai import AsyncOpenAI

    from app.config import Settings
    from app.llm import LLM, fallback_memo

    def handler(request: httpx.Request):
        content = json.dumps({"summary": "You talked about evals.", "linkedin_note": "Hi Priya, great meeting you!"})
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    llm = LLM(Settings("", "", "", "", "", "", nebius_api_key="nb"))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.chat_client = AsyncOpenAI(api_key="nb", base_url="https://x.example/v1", http_client=hc)
            return await llm.memo({}, {"name": "Priya Shah"}, "Merry Shipmas", "evals")

    assert asyncio.run(go()) == ("You talked about evals.", "Hi Priya, great meeting you!")
    assert fallback_memo({"name": "Priya"}, "Merry Shipmas", "") == (
        "You met at Merry Shipmas.", "Hi Priya, great meeting you at Merry Shipmas! I'd love to stay in touch.")


def test_old_database_still_answers_yes_and_explains_new_commands(client):
    """Before schema.sql is re-run the v8 tables are missing: plain replies still work."""
    store = client.app_state.store
    onboard(client, "web-old0001", "lu.ma/old", "climate vc partner", name="Priya")
    onboard(client, "web-old0002", "lu.ma/old", "founder building climate software")

    async def missing(*_a, **_k):
        raise httpx.HTTPStatusError("404", request=httpx.Request("GET", "http://x"), response=httpx.Response(404))

    store.linkedin_requests = missing
    store.request_linkedin = missing
    assert web(client, "web-old0002", "yes").startswith("Your match at lu.ma/old:")
    assert web(client, "web-old0002", "LINKEDIN 1") == brain.NOT_READY


def _llm_replying(content):
    from openai import AsyncOpenAI

    from app.config import Settings
    from app.llm import LLM

    def handler(request: httpx.Request):
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    llm = LLM(Settings("", "", "", "", "", "", nebius_api_key="nb"))

    async def go(me, matches):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.chat_client = AsyncOpenAI(api_key="nb", base_url="https://x.example/v1", http_client=hc)
            return await llm.match_copy(me, matches)

    return go


def test_match_copy_accepts_the_shapes_models_send():
    me, two = {"tags": ["rag"]}, [{"tags": ["rag"]}, {"tags": ["chess"]}]
    bare = json.dumps([{"why": "You both do RAG.", "opener": "Which retriever?"}, {"reason": "They play chess.", "icebreaker": "Blitz or classical?"}])
    assert asyncio.run(_llm_replying(bare)(me, two)) == [
        ("You both do RAG.", "Which retriever?", True), ("They play chess.", "Blitz or classical?", True)]
    fenced = '```json\n{"results": [{"why": "A", "open_with": "B?"}, {"why": "C", "opener": "D?"}]}\n```'
    assert [x[2] for x in asyncio.run(_llm_replying(fenced)(me, two))] == [True, True]
    # An item missing its opener isn't used; the retry (same reply here) fills that gap.
    partial = json.dumps({"matches": [{"why": "A", "opener": "B?"}, {"why": "C"}]})
    assert asyncio.run(_llm_replying(partial)(me, two)) == [("A", "B?", True), ("A", "B?", True)]
    # Nothing usable at all: plain fallbacks, marked so they aren't saved.
    assert [x[2] for x in asyncio.run(_llm_replying("sorry, no")(me, two))] == [False, False]


def test_match_copy_asks_again_for_matches_the_model_skipped():
    from openai import AsyncOpenAI

    from app.config import Settings
    from app.llm import LLM

    asked = []

    def handler(request: httpx.Request):
        sent = json.loads(json.loads(request.content)["messages"][1]["content"])
        asked.append(sent["count"])
        # First call answers only match 1; the retry answers what's left.
        items = [{"n": m["n"], "why": f"why {len(asked)}-{m['n']}", "opener": "Hi?"} for m in sent["matches"]][:1 if len(asked) == 1 else None]
        content = json.dumps({"matches": items})
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    llm = LLM(Settings("", "", "", "", "", "", nebius_api_key="nb"))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            llm.chat_client = AsyncOpenAI(api_key="nb", base_url="https://x.example/v1", http_client=hc)
            return await llm.match_copy({}, [{"tags": []}, {"tags": []}, {"tags": []}])

    out = asyncio.run(go())
    assert asked == [3, 2]
    assert [o[0] for o in out] == ["why 1-1", "why 2-1", "why 2-2"] and all(o[2] for o in out)


def test_voice_reason_names_the_cause():
    from app.llm import _voice_reason
    assert "credit" in _voice_reason(429, "insufficient_quota")
    assert "LLM_API_KEY" in _voice_reason(401, "invalid_api_key")
    assert "couldn't read" in _voice_reason(400, None)
    assert "didn't answer" in _voice_reason(None, None)


def test_transcribe_failure_logs_status_not_content(caplog):
    import asyncio
    from app.llm import LLM

    class Boom(Exception):
        status_code = 429
        body = {"code": "insufficient_quota", "message": "secret words"}

    class Audio:
        async def create(self, **kw):
            raise Boom()

    llm = LLM.__new__(LLM)
    llm.settings = type("S", (), {"transcribe_model": "whisper-1"})()
    llm.client = type("C", (), {"audio": type("A", (), {"transcriptions": Audio()})()})()
    with caplog.at_level("ERROR"):
        assert asyncio.run(llm.transcribe(b"abc", "note.webm")) is None
    assert "status=429 code=insufficient_quota" in caplog.text
    assert "secret words" not in caplog.text
    assert "credit" in llm.last_transcribe_error
