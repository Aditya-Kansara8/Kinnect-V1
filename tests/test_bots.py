"""Demo bots: loader is re-runnable, bots match real texters, bots are never texted."""

import asyncio

from app import brain, linq
from app.bots import is_bot_phone
from app.config import Settings
from scripts.load_bots import answers_for, bot_phone, load_bots, read_rows
from tests.test_app import list_only, FakeLLM, PROFILES, client, text_in  # noqa: F401 (fixture)

CSV = """name,role,company,interests,tech,hobbies,looking_for
Alice Example,Angel investor,Fund X,climate,python,climbing,founders
Bob Example,Product designer,Studio Y,ux,figma,film,engineers
Cy Example,ML engineer,Lab Z,ai,pytorch,chess,founders
"""

PROFILES.update({  # keyed by title, like FakeLLM
    "Angel investor": ("investor", ["climate", "ai", "saas"], ["founder"]),
    "Product designer": ("designer", ["art", "ux", "typography"], ["engineer"]),
    "ML engineer": ("ml engineer", ["ai", "climate", "robotics"], ["founder"]),
})


def test_bot_phone_numbers():
    assert [bot_phone(i) for i in (0, 14)] == ["+1-555-0100", "+1-555-0114"]
    assert is_bot_phone("+1-555-0100") and is_bot_phone("+15550114") and is_bot_phone("1 (555) 0101")
    assert not is_bot_phone("+14155550100") and not is_bot_phone("+15105550123") and not is_bot_phone(None)


def test_answers_keep_role_company_interests_tech_hobbies(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text(CSV)
    a = answers_for(read_rows(p)[0])
    assert a == {"what_they_do": "Angel investor at Fund X",
                 "interests": "climate; tech: python; hobbies: climbing", "wants": "founders"}


def test_loader_is_rerunnable_and_names_bots(client, tmp_path):
    p = tmp_path / "a.csv"
    p.write_text(CSV)
    store, llm = client.app_state.store, FakeLLM()
    first = asyncio.run(load_bots(store, llm, read_rows(p)))
    again = asyncio.run(load_bots(store, llm, read_rows(p)))
    assert first == {"added": 3, "skipped": 0, "no_embedding": 0}
    assert again == {"added": 0, "skipped": 3, "no_embedding": 0}
    bots = [store.people[bot_phone(i)] for i in range(3)]
    assert [b["name"] for b in bots] == ["Bot 1", "Bot 2", "Bot 3"]
    assert {b["event_key"] for b in bots} == {"name:merryshipmas"}
    assert {b["event_label"] for b in bots} == {"Merry Shipmas"}
    assert {b["step"] for b in bots} == {"ready"} and {b["source"] for b in bots} == {"sms"}
    assert bots[0]["role"] == "investor" and bots[0]["embedding"] == [0.9, 0.1, 0]
    assert [(b["title"], b["company"]) for b in bots] == [
        ("Angel investor", "Fund X"), ("Product designer", "Studio Y"), ("ML engineer", "Lab Z")]
    assert bots[0]["profile_text"] == (
        "Role: investor. Title: Angel investor at Fund X. Interests: climate, ai, saas. Wants to meet: founder.")


def test_bots_match_real_texters_but_are_never_texted(client, tmp_path, monkeypatch):
    p = tmp_path / "a.csv"
    p.write_text(CSV)
    asyncio.run(load_bots(client.app_state.store, FakeLLM(), read_rows(p)))

    phone = "+14155550188"
    for t in ("hi", "Merry Shipmas", "Sam", "founder building climate software", "Acme", "skip", "climate", "investors"):
        text_in(client, phone, t)
    # Investor bot (both-way fit) and ML engineer bot (one-way) match the real founder.
    assert client.sent[-1] == (phone, "You're in! 2 demo profiles fit you at Merry Shipmas, and real people will show up as they join. Want to see them?")
    text_in(client, phone, "MATCHES")
    assert list_only(client.sent[-1][1]).splitlines() == [
        brain.DEMO_HEADER.format(event="Merry Shipmas", n=2),
        "1. Bot 1, Angel investor at Fund X (demo): why-investor",
        '   Open with: "open-investor"',
        "2. Bot 3, ML engineer at Lab Z (demo): why-ml engineer",
        '   Open with: "open-ml engineer"',
        brain.DEMO_NOTE.format(event="Merry Shipmas"),
    ]
    assert all(not is_bot_phone(to) for to, _ in client.sent)
    assert client.app_state.store.notifications == []  # no heads-up claimed for bots


def test_building_column_goes_into_what_they_do(tmp_path):
    p = tmp_path / "b.csv"
    p.write_text("name,role,company,building,interests\nX,Founder,Tabletalk,an AI host,agents\n")
    assert answers_for(read_rows(p)[0])["what_they_do"] == "Founder at Tabletalk, building an AI host"


def test_real_people_get_no_demo_tag():
    from app.people import describe, display_role
    assert display_role("ml engineer", "+14155550100") == "ML engineer"
    assert display_role("ml engineer", "+1-555-0102") == "ML engineer (demo)"
    # A bot loaded before titles existed still reads clearly.
    assert describe({"phone": "+1-555-0102", "name": "Bot 3", "role": "ml engineer"}) == "Bot 3, ML engineer (demo)"


def test_send_text_refuses_bot_numbers():
    calls = []

    class C:
        async def post(self, *a, **k):
            calls.append(1)

    settings = Settings("tok", "", "https://x", "", "", "")
    assert asyncio.run(linq.send_text(C(), settings, "+1-555-0100", "hi")) is False
    assert calls == []
