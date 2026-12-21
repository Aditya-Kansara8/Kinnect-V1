import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import brain, linq
from app.brain import ASK_COMPANY, ASK_INTERESTS, ASK_NAME, ASK_WANTS, GREETING, NUDGE

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()

# Deterministic stand-in for the LLM: role/tags/wants come from the title,
# embeddings are 3-dim so tests can control similarity.
PROFILES = {
    "founder building climate software": ("founder", ["climate", "saas", "ai"], ["investor"]),
    "climate vc partner": ("investor", ["climate", "fintech", "ai"], ["founder"]),
    "product designer": ("designer", ["art", "ux", "typography"], ["engineer"]),
    "ml engineer at a startup": ("ml engineer", ["ai", "climate", "robotics"], ["founder"]),
}
VECTORS = {"founder": [1, 0, 0], "investor": [0.9, 0.1, 0], "designer": [0, 0, 1], "ml engineer": [0.7, 0.7, 0]}


class FakeLLM:
    def __init__(self):
        self.extract_calls = 0

    async def extract_profile(self, answers):
        self.extract_calls += 1
        self.last_answers = answers
        role, tags, wants = {k.lower(): v for k, v in PROFILES.items()}[answers["title"].lower()]
        return {"role": role, "tags": tags, "wants_roles": wants}

    async def embed(self, text):
        role = text.split("Role: ")[1].split(".")[0]
        return VECTORS[role]

    async def why_lines(self, me, matches):
        return [f"why-{m['role']}" for m in matches]

    async def match_copy(self, me, matches):
        self.copy_calls = getattr(self, "copy_calls", 0) + len(matches)
        return [(f"why-{m['role']}", f"open-{m['role']}") for m in matches]

    async def memo(self, me, other, event, note):
        return f"summary: {note}", f"Hi {(other.get('name') or '').split()[0]}, great meeting you at {event}!"

    client = object()


@pytest.fixture
def client(monkeypatch):
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "LINQ_API_TOKEN", "LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LINQ_NUMBER", "+15555550123")
    # Tests start without the demo bots; tests/test_demo_bots.py seeds them itself.
    monkeypatch.setenv("DEMO_BOTS", "0")
    monkeypatch.setenv("BRAIN_RATE_LIMIT", "100000")  # tests send many messages; tests/test_v8.py checks the limit
    monkeypatch.setenv("LINQ_WEBHOOK_SECRET", SECRET)
    sent = []

    async def fake_send(_client, _settings, to, text):
        sent.append((to, text))
        return True

    monkeypatch.setattr(linq, "send_text", fake_send)
    from app.main import app

    with TestClient(app) as c:
        app.state.llm = FakeLLM()
        c.app_state = app.state
        c.sent = sent
        yield c


def signed(body: dict, msg_id):
    raw = json.dumps(body).encode()
    ts = str(int(time.time()))
    key = base64.b64decode(SECRET.removeprefix("whsec_"))
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + raw, hashlib.sha256).digest()).decode()
    return raw, {"webhook-id": msg_id, "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}", "content-type": "application/json"}


_n = iter(range(10_000))


def text_in(client, phone, text, direction="inbound"):
    event_id = f"evt-{next(_n)}"
    body = {
        "api_version": "v3",
        "webhook_version": "2026-02-03",
        "event_type": "message.received",
        "event_id": event_id,
        "data": {
            "id": "msg",
            "direction": direction,
            "chat": {"id": "chat-1", "is_group": False},
            "sender_handle": {"handle": phone},
            "parts": [{"type": "text", "value": text}],
        },
    }
    raw, headers = signed(body, event_id)
    return client.post("/incoming", content=raw, headers=headers)


def list_only(text):
    """A match list without the follow-up lines under it (checked in tests/test_v8.py)."""
    return "\n".join(
        line for line in text.splitlines()
        if not line.startswith(("After you meet someone", "Your dashboard"))
    )


def web(client, sid, text):
    return client.post("/api/brain", json={"text": text, "phone": sid}).json()["reply"]


def onboard(client, sid, event, title, interests="stuff", wants="people", name="Sam", company="Acme"):
    """Browser-tester walk through the whole questionnaire. `title` picks the fake LLM profile."""
    return [web(client, sid, t) for t in ("hi", event, name, title, company, "skip", interests, wants)]


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_questionnaire_steps_and_saved_row(client):
    replies = onboard(client, "web-aaaaaa", "https://lu.ma/demo-night?tk=1", "founder building climate software",
                      "climate, b2b saas", "investors", name="I'm Priya Shah", company="at Ledgerly")
    assert replies[:6] == [
        GREETING, ASK_NAME, "Nice to meet you, Priya! What's your current title?", ASK_COMPANY, brain.ASK_LINKEDIN,
        ASK_INTERESTS,
    ]
    assert replies[6] == ASK_WANTS
    assert replies[7] == "You're one of the first at lu.ma/demo-night! Text MATCHES later to see who's joined."
    row = client.app_state.store.people["web-aaaaaa"]
    assert row["step"] == "waiting"
    assert row["event_key"] == "luma:demo-night"
    assert (row["name"], row["title"], row["company"]) == ("Priya Shah", "Founder building climate software", "Ledgerly")
    assert row["what_they_do"] == "Founder building climate software at Ledgerly"
    assert client.app_state.llm.last_answers["title"] == "Founder building climate software"
    assert row["interests_raw"] == "climate, b2b saas"
    assert row["wants_raw"] == "investors"
    assert row["role"] == "founder" and row["tags"] == ["climate", "saas", "ai"] and row["wants_roles"] == ["investor"]
    assert row["embedding"] == [1, 0, 0]
    assert row["profile_text"] == (
        "Role: founder. Title: Founder building climate software at Ledgerly. "
        "Interests: climate, saas, ai. Wants to meet: investor."
    )
    assert "Priya" not in row["profile_text"]
    assert client.app_state.llm.extract_calls == 1


def test_first_message_is_greeting_whatever_it_says_and_has_no_link(client):
    for i, first in enumerate(["START", "hi", "https://lu.ma/abc", "RESET"]):
        assert web(client, f"web-first{i}x", first) == GREETING
    assert "http" not in GREETING and "lu.ma" not in GREETING


def test_reset_starts_over(client):
    onboard(client, "web-resetx", "Demo Night", "product designer")
    assert web(client, "web-resetx", "reset") == GREETING
    row = client.app_state.store.people["web-resetx"]
    assert row["step"] == "event" and row["role"] is None and row["embedding"] is None
    assert row["name"] is None and row["title"] is None and row["company"] is None
    assert web(client, "web-resetx", "Other Event") == ASK_NAME


def test_matching_counts_and_top_three(client):
    ev = "lu.ma/demo"
    onboard(client, "web-inv001", ev, "climate vc partner", name="Priya Shah", company="Ledgerly")
    onboard(client, "web-ml0001", ev, "ml engineer at a startup", name="Ravi", company="Lab Z")
    onboard(client, "web-des001", ev, "product designer")
    onboard(client, "web-other1", "lu.ma/other", "climate vc partner")  # different event

    reply = onboard(client, "web-fnd001", ev, "founder building climate software")[-1]
    # investor (both-way role fit) and ml engineer (one-way + tags) match; designer doesn't.
    assert reply.startswith("You're in!\nYour match")

    # Strong fit first (the investor they asked for), then the loose-fit offer.
    top = list_only(web(client, "web-fnd001", "yes"))
    assert top.splitlines() == [
        "Your match at lu.ma/demo:",
        "1. Priya, Climate vc partner at Ledgerly: why-investor",
        '   Open with: "open-investor"',
        brain.HOW_TO_MEET.format(event="lu.ma/demo"),
        brain.LOOSE_OFFER.format(who="1 more person is", share="shares"),
    ]
    assert "web-" not in top and "Shah" not in top
    # MORE: the loose fits, numbered after the strong ones.
    more = list_only(web(client, "web-fnd001", "MORE"))
    assert more.splitlines()[:3] == [
        brain.LOOSE_HEADER.format(event="lu.ma/demo"),
        "2. Ravi, Ml engineer at a startup at Lab Z: why-ml engineer",
        '   Open with: "open-ml engineer"',
    ]
    assert web(client, "web-fnd001", "what?") == NUDGE


def test_sms_and_web_profiles_share_one_pool(client):
    """Texters and browser testers at the same event match each other, both ways."""
    onboard(client, "web-inv002", "Demo Night", "climate vc partner", name="Priya")
    for t in ("hi", "Demo Night", "Sam", "founder building climate software", "Acme", "skip", "x", "y"):
        assert text_in(client, "+14155550100", t).status_code == 200
    assert client.sent[-1][1].startswith("You're in!\nYour match")
    text_in(client, "+14155550100", "yes")
    assert "1. Priya, Climate vc partner at Acme: why-investor" in client.sent[-1][1]
    # And the browser tester sees the texter.
    assert "Sam, Founder building climate software at Acme" in web(client, "web-inv002", "MATCHES")


def test_incoming_replies_via_linq_and_ignores_outbound(client):
    text_in(client, "+14155550100", "hello")
    text_in(client, "+14155550100", "hello", direction="outbound")
    assert client.sent == [("+14155550100", GREETING)]


def test_incoming_rejects_bad_signature(client):
    raw, headers = signed({"event_type": "message.received"}, "evt-bad")
    headers["webhook-signature"] = "v1,AAAA"
    assert client.post("/incoming", content=raw, headers=headers).status_code == 401


def test_incoming_dedupes(client):
    body = {"event_type": "message.received", "event_id": "dup-1",
            "data": {"direction": "inbound", "sender_handle": {"handle": "+1415"}, "parts": [{"type": "text", "value": "hi"}]}}
    raw, headers = signed(body, "dup-1")
    client.post("/incoming", content=raw, headers=headers)
    client.post("/incoming", content=raw, headers=headers)
    assert len(client.sent) == 1


def test_legacy_payload_parses():
    event = {"event_type": "message.received",
             "data": {"from": "+14155550111", "is_from_me": False, "message": {"parts": [{"type": "text", "value": "hi"}]}}}
    assert linq.parse_inbound(event) == ("+14155550111", "hi")


def test_turns_are_redacted(client):
    text_in(client, "+14155550100", "hi")
    web(client, "web-redact1", "hi")
    web(client, "web-redact1", "Demo")
    web(client, "web-redact1", "Zanele Okonkwo")  # the name step: logged as [name]
    web(client, "web-redact1", "I'm Priya Shah, call +1 415 555 0199")
    body = json.dumps(client.get("/api/turns").json())
    assert "4155550100" not in body and "Priya" not in body and "555 0199" not in body
    assert "Zanele" not in body and "Okonkwo" not in body
    assert "web-redact1" not in body


def test_home_page(client):
    first = client.get("/")
    assert "sms:+15555550123?&amp;body=START" in first.text
    assert "1 visit<" in first.text
    assert "2 visits" in client.get("/").text


def test_you_are_in_wording():
    assert brain.you_are_in(1, "X") == "You're in! 1 person at X matches you. Want your match?"
    assert brain.you_are_in(5, "X") == "You're in! 5 people at X match you. Want the list?"


def test_is_yes():
    assert all(brain.is_yes(t) for t in ["YES", "yes!", "Yes please", "y", "sure", "top 3"])
    assert not any(brain.is_yes(t) for t in ["no", "later", "who are they"])


class TimedLLM(FakeLLM):
    """FakeLLM that records model calls the way the real client does."""

    async def extract_profile(self, answers):
        from app.llm import ModelCall, _calls

        _calls.get().append(ModelCall("Qwen/Qwen3-30B-A3B-Instruct-2507", 812))
        return await super().extract_profile(answers)


def test_brain_returns_model_and_latency(client, caplog):
    client.app_state.llm = TimedLLM()
    sid = "web-timed01"
    for t in ("hi", "Demo Night", "Sam", "founder building climate software", "Acme", "skip", "climate"):
        r = client.post("/api/brain", json={"text": t, "phone": sid}).json()
        assert r["model"] is None and r["latency_ms"] is None  # questions need no model
    r = client.post("/api/brain", json={"text": "investors", "phone": sid}).json()
    assert r["model"] == "Qwen/Qwen3-30B-A3B-Instruct-2507" and r["latency_ms"] == 812

    caplog.set_level("INFO", logger="kinnect")
    for t in ("hi", "Demo Night", "Sam", "founder building climate software", "Acme", "skip", "climate", "investors"):
        text_in(client, "+14155550199", t)
    assert "Answered by Qwen/Qwen3-30B-A3B-Instruct-2507 in 812 ms" in caplog.text
