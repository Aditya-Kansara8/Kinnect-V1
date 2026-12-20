"""Cold start, heads-up texts to existing matches, duplicate guard and hourly cap."""

from datetime import datetime, timedelta, timezone

import pytest

from app import brain
from tests.test_app import FakeLLM, PROFILES, VECTORS, client, signed, text_in  # noqa: F401 (fixture)

PROFILES.update({
    "angel investor": ("investor", ["climate", "ai", "saas"], ["founder"]),
    "visual artist": ("artist", ["painting", "film", "poetry"], ["curator"]),
})
VECTORS.update({"artist": [0, 1, 0]})


def finish(client, phone, does, event="lu.ma/demo", name="Sam", company="Acme"):
    """Text the whole questionnaire as an SMS user. `does` is the title."""
    for t in ("hi", event, name, does, company, "skip", "things", "people"):
        assert text_in(client, phone, t).status_code == 200


def texts_to(client, phone):
    return [t for p, t in client.sent if p == phone]


def heads_ups(client, phone):
    return [t for t in texts_to(client, phone) if t.startswith("New match at")]


def test_first_person_at_event_waits(client):
    finish(client, "+10000000001", "founder building climate software", event="lu.ma/new")
    assert texts_to(client, "+10000000001")[-1] == (
        "You're one of the first at lu.ma/new! I'll text you as soon as someone who fits joins."
    )
    assert client.app_state.store.people["+10000000001"]["step"] == "waiting"
    text_in(client, "+10000000001", "MATCHES")
    assert texts_to(client, "+10000000001")[-1] == (
        "No one who fits at lu.ma/new yet. I'll text you as soon as someone does."
    )


def test_waiting_person_is_pinged_when_someone_who_fits_joins(client):
    finish(client, "+10000000001", "founder building climate software", event="lu.ma/new")
    finish(client, "+10000000002", "angel investor", event="lu.ma/new", name="Dana Cho", company="Fund X")
    assert heads_ups(client, "+10000000001") == [
        "New match at lu.ma/new: Dana, Angel investor at Fund X, why-investor. Reply MATCHES to see your list."
    ]
    assert "+10000000002" not in heads_ups(client, "+10000000001")[0]
    assert client.app_state.store.people["+10000000001"]["step"] == "ready"
    assert texts_to(client, "+10000000002")[-1] == "You're in! 1 person at lu.ma/new matches you. Want your match?"


def test_eleventh_person_matches_two_of_ten(client):
    existing = {f"+1000000010{i}": "visual artist" for i in range(8)}
    existing["+10000000201"] = "angel investor"
    existing["+10000000202"] = "climate vc partner"
    for phone, does in existing.items():
        finish(client, phone, does)
    client.sent.clear()

    finish(client, "+10000000299", "founder building climate software", name="Grace Liu", company="Tabletalk")

    pinged = sorted({p for p, t in client.sent if t.startswith("New match at")})
    assert pinged == ["+10000000201", "+10000000202"]
    for phone in pinged:
        assert heads_ups(client, phone) == [
            "New match at lu.ma/demo: Grace, Founder building climate software at Tabletalk, why-founder. "
            "Reply MATCHES to see your list."
        ]
    assert texts_to(client, "+10000000299")[-1] == "You're in! 2 people at lu.ma/demo match you. Want the list?"

    # MATCHES sends every match, best fit first.
    text_in(client, "+10000000299", "MATCHES")
    assert texts_to(client, "+10000000299")[-1].splitlines()[0] == "Your matches at lu.ma/demo, best fit first:"
    # And the investors can pull their list right away.
    text_in(client, "+10000000201", "matches")
    assert "1. Grace, Founder building climate software at Tabletalk: why-founder" in texts_to(client, "+10000000201")[-1]


def test_same_pair_is_never_pinged_twice(client):
    finish(client, "+10000000301", "angel investor")
    finish(client, "+10000000302", "founder building climate software")
    # The founder starts over and finishes the same profile again.
    text_in(client, "+10000000302", "RESET")
    finish(client, "+10000000302", "founder building climate software")
    assert len(heads_ups(client, "+10000000301")) == 1
    assert len(client.app_state.store.notifications) == 1


def test_hourly_cap_of_three(client):
    now = [datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)]
    client.app_state.store.clock = lambda: now[0]

    finish(client, "+10000000401", "angel investor")
    for i in range(4):
        finish(client, f"+1000000050{i}", "founder building climate software")
    assert len(heads_ups(client, "+10000000401")) == 3  # 4th founder skipped

    now[0] += timedelta(minutes=61)
    finish(client, "+10000000509", "founder building climate software")
    assert len(heads_ups(client, "+10000000401")) == 4


def test_matches_before_finishing_reasks_current_question(client):
    text_in(client, "+10000000601", "hi")
    text_in(client, "+10000000601", "lu.ma/demo")
    text_in(client, "+10000000601", "MATCHES")
    assert texts_to(client, "+10000000601")[-1] == "Almost there. What's your name?"
    assert client.app_state.store.people["+10000000601"]["step"] == "name"


def test_texters_and_web_testers_notify_each_other(client):
    web = lambda sid, t: client.post("/api/brain", json={"text": t, "phone": sid}).json()["reply"]
    finish(client, "+10000000701", "angel investor")  # a texter
    client.sent.clear()
    for t in ("hi", "lu.ma/demo", "Bo", "founder building climate software", "Co", "skip", "x", "y"):
        reply = web("web-founder01", t)
    assert reply == "You're in! 1 person at lu.ma/demo matches you. Want your match?"
    # The texter gets a real heads-up text about the browser tester.
    assert [to for to, _ in client.sent] == ["+10000000701"]
    assert client.sent[0][1].startswith("New match at lu.ma/demo: Bo, Founder building climate software at Co")

    # A texter who joins later: the browser tester's heads-up is only logged (no phone to text).
    client.sent.clear()
    finish(client, "+10000000702", "climate vc partner")
    assert all(to != "web-founder01" for to, _ in client.sent)
    logged = [t for t in client.app_state.store.turns if t["phone"] == "web-founder01" and t["text"].startswith("New match")]
    assert len(logged) == 1


def test_reason_fragment():
    assert brain._reason_fragment("You both love climate.") == "you both love climate"
    assert brain._reason_fragment("AI people unite!") == "AI people unite"
