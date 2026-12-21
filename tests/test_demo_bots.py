"""Bot1-Bot3: match every profile at every event, shown as demo, never counted or texted."""

import asyncio

from fastapi.testclient import TestClient

from app import brain, followups
from app.bots import is_bot_phone
from app.demo_bots import DEMO_BOTS, seed_demo_bots
from tests.test_app import FakeLLM, PROFILES, VECTORS, client, text_in, web  # noqa: F401 (fixture)

PROFILES.update({"Pastry chef": ("pastry chef", ["baking", "travel", "jazz"], ["sommelier"])})
VECTORS.update({"pastry chef": [0, 0.2, 0.9]})

BOT_PROFILES = {  # the bots' own fake extraction, kept out of the shared PROFILES table
    "ML Engineer": ("ml engineer", ["rag", "agents", "evals"], ["founder", "designer", "engineer"]),
    "Founder": ("founder", ["voice ai", "startups", "community"], ["engineer", "investor", "designer"]),
    "Product Designer": ("designer", ["design systems", "dx", "ux research"], ["founder", "engineer"]),
}


class BotLLM(FakeLLM):
    async def extract_profile(self, answers):
        role, tags, wants = BOT_PROFILES[answers["title"]]
        return {"role": role, "tags": tags, "wants_roles": wants}


def seed(client):
    return asyncio.run(seed_demo_bots(client.app_state.store, BotLLM()))


def last(client, phone):
    return [t for p, t in client.sent if p == phone][-1]


def no_openers(text):
    """The list without its "Open with" lines (checked in their own tests)."""
    return "\n".join(
        line for line in text.splitlines()
        if not line.startswith(("   Open with: ", "After you meet someone", "Your dashboard"))
    )


def finish(client, phone, title, event="lu.ma/brunch", name="Sam", company="Acme"):
    for t in ("hi", event, name, title, company, "skip", "things", "people"):
        text_in(client, phone, t)


def test_seeding_is_idempotent_and_named_bot1_to_bot3(client):
    assert seed(client) == 3
    assert seed(client) == 0
    bots = [client.app_state.store.people[b["phone"]] for b in DEMO_BOTS]
    assert [b["name"] for b in bots] == ["Bot1", "Bot2", "Bot3"]
    assert all(b["match_everyone"] and b["step"] == "ready" and is_bot_phone(b["phone"]) for b in bots)
    assert bots[0]["profile_text"].startswith("Role: ml engineer. Title: ML Engineer at Ledgerly.")


def test_startup_seeds_bots_by_default(monkeypatch):
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DEMO_BOTS", "1")
    from app.main import app

    with TestClient(app):
        names = sorted(p["name"] for p in app.state.store.people.values() if p.get("match_everyone"))
    assert names == ["Bot1", "Bot2", "Bot3"]


def test_first_timer_is_offered_demo_matches(client):
    seed(client)
    finish(client, "+14155550101", "Pastry chef", event="Croissant Club")  # nobody remotely similar
    assert last(client, "+14155550101") == (
        "You're one of the first at Croissant Club! I'll text you as soon as someone who fits joins. "
        "Want to see 3 demo matches meanwhile? Reply YES."
    )
    assert client.app_state.store.people["+14155550101"]["step"] == "waiting"

    text_in(client, "+14155550101", "yes")
    lines = no_openers(last(client, "+14155550101")).splitlines()
    assert lines[0] == "No one at Croissant Club yet, so here are 3 demo matches to show how it works:"
    assert lines[-1] == "These are demo profiles to show how it works. Real people at Croissant Club will show up here as they join."
    lines = lines[:-1]
    assert [line[:3] for line in lines[1:]] == ["1. ", "2. ", "3. "]
    assert sorted(line.split(":")[0][3:] for line in lines[1:]) == [
        "Bot1, ML Engineer at Ledgerly (demo)",
        "Bot2, Founder at Tabletalk (demo)",
        "Bot3, Product Designer at Northlight Studio (demo)",
    ]
    # Still waiting for a real match: the demo list doesn't change that.
    assert client.app_state.store.people["+14155550101"]["step"] == "waiting"


def test_bots_match_every_profile_and_every_event(client):
    seed(client)
    for i, (title, event) in enumerate([("Pastry chef", "A"), ("founder building climate software", "B"),
                                        ("product designer", "C")]):
        phone = f"+1415555020{i}"
        finish(client, phone, title, event=event)
        text_in(client, phone, "MATCHES")
        shown = last(client, phone)
        assert shown.count("(demo)") == 3, shown


def test_real_people_come_first_and_bots_fill_the_rest(client):
    seed(client)
    finish(client, "+14155550301", "climate vc partner", name="Priya Shah", company="Fund X")
    finish(client, "+14155550302", "founder building climate software", name="Grace", company="Tabletalk")
    # Count is real people only; demo profiles get their own section after them.
    assert last(client, "+14155550302").startswith("You're in!\nYour match")
    text_in(client, "+14155550302", "yes")
    lines = no_openers(last(client, "+14155550302")).splitlines()
    assert lines[0] == "Your match at lu.ma/brunch:"
    assert lines[1].startswith("1. Priya, Climate vc partner at Fund X:")
    assert lines[2] == brain.HOW_TO_MEET.format(event="lu.ma/brunch")
    assert lines[3] == brain.BOTS_HEADER
    assert all(line.startswith("- ") and "(demo)" in line for line in lines[4:])
    assert lines[4:]


def test_bots_are_never_texted_or_notified(client):
    seed(client)
    finish(client, "+14155550401", "founder building climate software")
    finish(client, "+14155550402", "climate vc partner")
    assert all(not is_bot_phone(to) for to, _ in client.sent)
    bot_ids = {client.app_state.store.people[b["phone"]]["id"] for b in DEMO_BOTS}
    assert not any(n["person_id"] in bot_ids for n in client.app_state.store.notifications)


def test_browser_testers_see_bots_too(client):
    seed(client)
    for t in ("hi", "Demo Day", "Ann", "Pastry chef", "Bakery", "skip", "x", "y"):
        reply = web(client, "web-bots0001", t)
    assert reply.endswith("Want to see 3 demo matches meanwhile? Reply YES.")
    assert web(client, "web-bots0001", "MATCHES").count("(demo)") == 3


def test_schema_inserts_the_same_bots():
    from pathlib import Path

    sql = (Path(__file__).resolve().parent.parent / "supabase" / "schema.sql").read_text()
    for b in DEMO_BOTS:
        assert f"('{b['phone']}', '{b['name']}', '{b['title']}', '{b['company']}'" in sql
    assert "match_everyone = true" in sql


def test_more_than_three_people_are_all_listed_then_bots_for_demo(client):
    seed(client)
    for i, title in enumerate(["climate vc partner", "climate vc partner", "ml engineer at a startup", "climate vc partner"]):
        finish(client, f"+1415555060{i}", title, name=f"P{i}", company=f"Co{i}")
    finish(client, "+14155550699", "founder building climate software", name="Grace", company="Tabletalk")
    assert last(client, "+14155550699").startswith("You're in!\nYour match")
    text_in(client, "+14155550699", "list")
    lines = no_openers(last(client, "+14155550699")).splitlines()
    assert lines[0] == brain.RANKED_HEADER.format(event="lu.ma/brunch")
    # The three investors Grace asked for, then the loose-fit offer, then bots.
    assert [line[:3] for line in lines[1:4]] == ["1. ", "2. ", "3. "]
    assert not any("(demo)" in line for line in lines[1:4])  # every real person before any bot
    assert lines[4] == brain.HOW_TO_MEET.format(event="lu.ma/brunch")
    assert lines[5].startswith("Want loose fits too?")
    assert lines[6] == brain.BOTS_HEADER
    assert lines[7:] and all(line.startswith("- ") and "(demo)" in line for line in lines[7:])
    assert len(lines[7:]) <= followups.DEMO_SHOWN
    text_in(client, "+14155550699", "MORE")
    assert no_openers(last(client, "+14155550699")).splitlines()[1].startswith("4. ")


def test_long_lists_are_capped_with_a_count(client, monkeypatch):
    monkeypatch.setattr(followups, "MAX_LISTED", 2)
    for i in range(4):
        finish(client, f"+1415555070{i}", "climate vc partner", name=f"P{i}")
    finish(client, "+14155550799", "founder building climate software", name="Grace")
    text_in(client, "+14155550799", "yes")
    lines = no_openers(last(client, "+14155550799")).splitlines()
    assert lines[1].startswith("1. ") and lines[2].startswith("2. ")
    assert lines[3] == "+2 more at lu.ma/brunch."
