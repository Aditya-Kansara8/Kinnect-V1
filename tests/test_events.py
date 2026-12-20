"""Different spellings and links of one event land on the same event."""

import re
from pathlib import Path

import pytest

from app.brain import ASK_NAME, CONFIRMED, DID_YOU_MEAN, KEPT
from app.event_match import EVENT_ALIASES
from tests.test_app import client, onboard, web  # noqa: F401  (fixture)

SHIPMAS = "name:merryshipmas"


def event_of(client, sid):
    row = client.app_state.store.people[sid]
    return row["event_key"], row["event_label"], row["step"]


@pytest.mark.parametrize(
    "typed",
    [
        "merry shipmas",
        "MerryShipmas",
        "Merry Shipma",
        "merryshipmas",
        "Merry Shipmas!",
        "Mery Shipmas",
        "https://luma.com/9t2p2jjs?tk=BvGMW2",
        "lu.ma/9t2p2jjs",
        "going to luma.com/9t2p2jjs tonight",
    ],
)
def test_merry_shipmas_spellings_are_one_event(client, typed):
    sid = "web-shipmas01"
    web(client, sid, "hi")
    reply = web(client, sid, typed)
    assert reply in (ASK_NAME, "Got it: Merry Shipmas. What's your name?")
    assert event_of(client, sid) == (SHIPMAS, "Merry Shipmas", "name")


def test_spellings_match_each_other(client):
    onboard(client, "web-shipmas01", "MerryShipmas", "founder building climate software")
    last = onboard(client, "web-shipmas02", "https://luma.com/9t2p2jjs?tk=BvGMW2", "climate vc partner")
    assert last[-1].startswith("You're in! 1 person at Merry Shipmas matches you.")


def test_typo_of_an_event_people_joined_merges(client):
    onboard(client, "web-croiss01", "Croissant Club", "founder building climate software")
    web(client, "web-croiss02", "hi")
    assert web(client, "web-croiss02", "croisant club") == "Got it: Croissant Club. What's your name?"
    assert event_of(client, "web-croiss02") == ("name:croissantclub", "Croissant Club", "name")


def test_unsure_asks_and_yes_joins(client):
    sid = "web-unsure01"
    web(client, sid, "hi")
    reply = web(client, sid, "Merry Shipmas NYC")
    assert reply == DID_YOU_MEAN.format(suggested="Merry Shipmas", typed="Merry Shipmas NYC")
    assert reply == ("Did you mean Merry Shipmas? Which event are you at?\n1. Merry Shipmas\n"
                     "2. Merry Shipmas NYC (a separate event)\nReply 1 or 2.")
    assert event_of(client, sid)[2] == "event_confirm"
    assert web(client, sid, "1") == CONFIRMED.format(event="Merry Shipmas")
    assert event_of(client, sid) == (SHIPMAS, "Merry Shipmas", "name")
    assert client.app_state.store.people[sid]["asking"] is None


def test_unsure_no_keeps_what_they_typed(client):
    sid = "web-unsure02"
    web(client, sid, "hi")
    assert web(client, sid, "Shipmas").startswith("Did you mean Merry Shipmas?")
    assert web(client, sid, "No") == KEPT.format(event="Shipmas")
    assert event_of(client, sid) == ("name:shipmas", "Shipmas", "name")
    assert client.app_state.store.people[sid]["asking"] is None


def test_unsure_then_a_different_answer_starts_over(client):
    sid = "web-unsure03"
    web(client, sid, "hi")
    web(client, sid, "Merry Shipmas party")
    assert web(client, sid, "lu.ma/demo-night") == ASK_NAME
    assert event_of(client, sid) == ("luma:demo-night", "lu.ma/demo-night", "name")


def test_unrelated_and_short_names_are_new_events(client):
    web(client, "web-new00001", "hi")
    assert web(client, "web-new00001", "AI Builders Night") == ASK_NAME
    web(client, "web-new00002", "hi")
    onboard(client, "web-new00003", "Expo", "founder building climate software")
    assert web(client, "web-new00002", "Exp") == ASK_NAME  # too short to guess
    assert event_of(client, "web-new00002")[0] == "name:exp"


def test_reset_during_confirm_clears_it(client):
    sid = "web-unsure04"
    web(client, sid, "hi")
    web(client, sid, "Shipmas")
    web(client, sid, "RESET")
    row = client.app_state.store.people[sid]
    assert row["step"] == "event" and row["asking"] is None


def test_schema_has_the_same_aliases():
    sql = (Path(__file__).parent.parent / "supabase" / "schema.sql").read_text()
    block = sql.split("insert into public.event_aliases")[1].split("on conflict")[0]
    rows = re.findall(r"\('([^']+)',\s*'([^']+)',\s*'([^']+)'\)", block)
    assert {a: (k, label) for a, k, label in rows} == EVENT_ALIASES


@pytest.mark.parametrize("pick,expected", [
    ("Merry Shipmas", (SHIPMAS, "Merry Shipmas", "name")),
    ("yes", (SHIPMAS, "Merry Shipmas", "name")),
    ("2", ("name:merryshipmasnyc", "Merry Shipmas NYC", "name")),
    ("Merry Shipmas NYC", ("name:merryshipmasnyc", "Merry Shipmas NYC", "name")),
    ("no", ("name:merryshipmasnyc", "Merry Shipmas NYC", "name")),
])
def test_did_you_mean_takes_a_number_name_or_yes_no(client, pick, expected):
    sid = "web-unsure05"
    web(client, sid, "hi")
    r = client.post("/api/brain", json={"text": "Merry Shipmas NYC", "phone": sid}).json()
    assert r["suggestions"] == ["Merry Shipmas", "Merry Shipmas NYC"]  # the two options as buttons
    web(client, sid, pick)
    assert event_of(client, sid) == expected
