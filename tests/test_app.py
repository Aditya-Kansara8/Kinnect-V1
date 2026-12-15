import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import brain, linq
from app.brain import ASK_INTERESTS, ASK_ROLE, ASK_WANTS, GREETING, NUDGE

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()

# Deterministic stand-in for the LLM: role/tags/wants come from the answers,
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
        role, tags, wants = PROFILES[answers["what_they_do"]]
        return {"role": role, "tags": tags, "wants_roles": wants}

    async def embed(self, text):
        role = text.split("Role: ")[1].split(".")[0]
        return VECTORS[role]

    async def why_lines(self, me, matches):
        return [f"why-{m['role']}" for m in matches]


@pytest.fixture
def client(monkeypatch):
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "LINQ_API_TOKEN", "LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LINQ_NUMBER", "+15555550123")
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


def web(client, sid, text):
    return client.post("/api/brain", json={"text": text, "phone": sid}).json()["reply"]


def onboard(client, sid, event, does, interests="stuff", wants="people"):
    replies = [web(client, sid, t) for t in ("hi", event, does, interests, wants)]
    return replies


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_questionnaire_steps_and_saved_row(client):
    replies = onboard(client, "web-aaaaaa", "https://lu.ma/demo-night?tk=1", "founder building climate software",
                      "climate, b2b saas", "investors")
    assert replies[:4] == [GREETING, ASK_ROLE, ASK_INTERESTS, ASK_WANTS]
    assert replies[4] == "You're one of the first at lu.ma/demo-night! I'll text you as soon as someone who fits joins."
    row = client.app_state.store.people["web-aaaaaa"]
    assert row["step"] == "waiting"
    assert row["event_key"] == "luma:demo-night"
    assert row["what_they_do"] == "founder building climate software"
    assert row["interests_raw"] == "climate, b2b saas"
    assert row["wants_raw"] == "investors"
    assert row["role"] == "founder" and row["tags"] == ["climate", "saas", "ai"] and row["wants_roles"] == ["investor"]
    assert row["embedding"] == [1, 0, 0] and row["profile_text"].startswith("Role: founder.")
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
    assert web(client, "web-resetx", "Other Event") == ASK_ROLE


def test_matching_counts_and_top_three(client):
    ev = "lu.ma/demo"
    onboard(client, "web-inv001", ev, "climate vc partner")
    onboard(client, "web-ml0001", ev, "ml engineer at a startup")
    onboard(client, "web-des001", ev, "product designer")
    onboard(client, "web-other1", "lu.ma/other", "climate vc partner")  # different event

    reply = onboard(client, "web-fnd001", ev, "founder building climate software")[-1]
    # investor (both-way role fit) and ml engineer (one-way + tags) match; designer doesn't.
    assert reply == "You're in! 2 people at lu.ma/demo match you. Want your top 2?"

    top = web(client, "web-fnd001", "yes")
    assert top.splitlines() == [
        "Your top 2 at lu.ma/demo:",
        "1. Investor: why-investor",
        "2. ML engineer: why-ml engineer",
    ]
    assert "web-" not in top
    assert web(client, "web-fnd001", "what?") == NUDGE


def test_sms_and_web_profiles_never_match(client):
    onboard(client, "web-inv002", "Demo Night", "climate vc partner")
    for t in ("hi", "Demo Night", "founder building climate software", "x", "y"):
        assert text_in(client, "+14155550100", t).status_code == 200
    assert client.sent[-1][1].startswith("You're one of the first at Demo Night")
    assert client.app_state.store.notifications == []  # the web investor was never pinged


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
    web(client, "web-redact1", "I'm Priya Shah, call +1 415 555 0199")
    body = json.dumps(client.get("/api/turns").json())
    assert "4155550100" not in body and "Priya" not in body and "555 0199" not in body
    assert "web-redact1" not in body


def test_home_page(client):
    first = client.get("/")
    assert "sms:+15555550123?&amp;body=START" in first.text
    assert "1 visit<" in first.text
    assert "2 visits" in client.get("/").text


def test_you_are_in_wording():
    assert brain.you_are_in(1, "X") == "You're in! 1 person at X matches you. Want your match?"
    assert brain.you_are_in(5, "X") == "You're in! 5 people at X match you. Want your top 3?"


def test_is_yes():
    assert all(brain.is_yes(t) for t in ["YES", "yes!", "Yes please", "y", "sure", "top 3"])
    assert not any(brain.is_yes(t) for t in ["no", "later", "who are they"])
