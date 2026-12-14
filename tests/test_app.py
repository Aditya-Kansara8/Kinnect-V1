import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import linq
from app.brain import JOINED, NEED_LINK, NEED_START, WELCOME, split_link_and_intro
from app.redact import redact_text

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()


@pytest.fixture
def client(monkeypatch):
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "LINQ_API_TOKEN"):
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
        c.sent = sent
        yield c


def signed(body: dict, msg_id="evt-1"):
    raw = json.dumps(body).encode()
    ts = str(int(time.time()))
    key = base64.b64decode(SECRET.removeprefix("whsec_"))
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + raw, hashlib.sha256).digest()).decode()
    return raw, {"webhook-id": msg_id, "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}", "content-type": "application/json"}


def event_v2(text, phone="+14155550100", event_id="evt-1"):
    return {
        "api_version": "v3",
        "webhook_version": "2026-02-03",
        "event_type": "message.received",
        "event_id": event_id,
        "data": {
            "id": "msg-1",
            "direction": "inbound",
            "chat": {"id": "chat-1", "is_group": False},
            "sender_handle": {"handle": phone},
            "parts": [{"type": "text", "value": text}],
        },
    }


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_brain_flow(client):
    sid = "web-test-session-1"
    post = lambda t: client.post("/api/brain", json={"text": t, "phone": sid}).json()["reply"]
    assert post("hello") == NEED_START
    assert post("start") == WELCOME
    assert post("just me") == NEED_LINK
    assert post("https://lu.ma/abc I'm Sam, building voice agents") == JOINED
    assert post("anything") == JOINED
    from app.main import app
    person = app.state.store.people[sid]
    assert person["event_link"] == "https://lu.ma/abc"
    assert person["intro"] == "I'm Sam, building voice agents"
    assert person["status"] == "joined"


def test_incoming_replies_via_linq(client):
    raw, headers = signed(event_v2("START"))
    assert client.post("/incoming", content=raw, headers=headers).status_code == 200
    raw, headers = signed(event_v2("lu.ma/xyz designer who loves maps", event_id="evt-2"), "evt-2")
    assert client.post("/incoming", content=raw, headers=headers).status_code == 200
    assert client.sent == [("+14155550100", WELCOME), ("+14155550100", JOINED)]
    from app.main import app
    assert app.state.store.people["+14155550100"]["event_link"] == "https://lu.ma/xyz"


def test_incoming_rejects_bad_signature(client):
    raw, headers = signed(event_v2("START"))
    headers["webhook-signature"] = "v1,AAAA"
    assert client.post("/incoming", content=raw, headers=headers).status_code == 401


def test_incoming_dedupes_and_ignores_outbound(client):
    raw, headers = signed(event_v2("START"))
    client.post("/incoming", content=raw, headers=headers)
    client.post("/incoming", content=raw, headers=headers)
    out = event_v2("START", event_id="evt-3")
    out["data"]["direction"] = "outbound"
    raw, headers = signed(out, "evt-3")
    client.post("/incoming", content=raw, headers=headers)
    assert len(client.sent) == 1


def test_legacy_payload_parses():
    event = {
        "event_type": "message.received",
        "data": {"chat_id": "c", "from": "+14155550111", "is_from_me": False,
                 "message": {"parts": [{"type": "text", "value": "START"}]}},
    }
    assert linq.parse_inbound(event) == ("+14155550111", "START")


def test_turns_are_redacted(client):
    raw, headers = signed(event_v2("START"))
    client.post("/incoming", content=raw, headers=headers)
    client.post("/api/brain", json={"text": "START", "phone": "web-test-session-2"})
    client.post("/api/brain", json={"text": "lu.ma/a I'm Priya Shah, call +1 415 555 0199", "phone": "web-test-session-2"})
    body = json.dumps(client.get("/api/turns").json())
    assert "4155550100" not in body and "+1415" not in body
    assert "Priya" not in body and "Shah" not in body and "555 0199" not in body
    assert "web-test-session-2" not in body


def test_home_page_counts_visits(client):
    first = client.get("/")
    assert "sms:+15555550123?&amp;body=START" in first.text
    assert "1 visit<" in first.text
    assert "2 visits" in client.get("/").text


@pytest.mark.parametrize("text,link,intro", [
    ("https://lu.ma/abc. PM at a fintech", "https://lu.ma/abc", "PM at a fintech"),
    ("I build robots www.eventbrite.com/e/123", "https://www.eventbrite.com/e/123", "I build robots"),
    ("no link here", None, "no link here"),
])
def test_split(text, link, intro):
    assert split_link_and_intro(text) == (link, intro)


def test_redact_keeps_non_names():
    assert redact_text("I'm a designer") == "I'm a designer"
    assert redact_text("Hi, my name is Ana") == "Hi, my name is [name]"
