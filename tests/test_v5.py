"""v5: newcomers who don't know what event to type, quick replies, demo attendees online, texter count."""

from app.brain import ASK_EVENT_AGAIN, ASK_NAME, CONFIRMED, GREETING
from tests.test_app import list_only, client, onboard, text_in, web  # noqa: F401  (fixture)


def brain(client, sid, text):
    return client.post("/api/brain", json={"text": text, "phone": sid}).json()


def test_greeting_suggests_the_event(client):
    assert GREETING.endswith("Send the Luma link or the name, like Merry Shipmas.")


def test_unsure_newcomer_is_offered_the_featured_event(client):
    sid = "web-unsure-v5a"
    web(client, sid, "hi")
    reply = web(client, sid, "idk, a hackathon?")
    assert reply == ("No problem. Kinnect is running at Merry Shipmas tonight. Is that yours? "
                     "Reply YES, or send your event's name or Luma link.")
    assert web(client, sid, "yes") == CONFIRMED.format(event="Merry Shipmas")
    row = client.app_state.store.people[sid]
    assert (row["event_key"], row["event_label"], row["step"]) == ("name:merryshipmas", "Merry Shipmas", "name")


def test_unsure_then_no_asks_again(client):
    sid = "web-unsure-v5b"
    web(client, sid, "hi")
    web(client, sid, "not sure")
    assert web(client, sid, "No") == ASK_EVENT_AGAIN
    assert client.app_state.store.people[sid]["step"] == "event"


def test_unsure_then_real_event_name(client):
    sid = "web-unsure-v5c"
    web(client, sid, "hi")
    web(client, sid, "?")
    assert web(client, sid, "Demo Night") == ASK_NAME
    assert client.app_state.store.people[sid]["event_key"] == "name:demonight"


def test_event_names_starting_with_no_are_events(client):
    web(client, "web-nocode-v5", "hi")
    assert web(client, "web-nocode-v5", "No Code Summit") == ASK_NAME


def test_quick_replies_follow_the_step(client):
    sid = "web-chips-v5"
    assert brain(client, sid, "hi")["suggestions"] == ["Merry Shipmas", "Not sure"]
    assert brain(client, sid, "Merry Shipmas")["suggestions"] == []  # name: personal, no chips (edit icon fixes typos)
    for t in ("Sam", "founder building climate software"):
        brain(client, sid, t)
    assert brain(client, sid, "Acme")["suggestions"] == ["Skip"]
    brain(client, sid, "skip")
    assert brain(client, sid, "climate")["suggestions"] == ["Founders", "ML engineers", "Designers"]


def test_online_testers_see_demo_attendees_at_the_event(client):
    store = client.app_state.store
    store.people["+1-555-0113"] = {
        "id": "bot-13", "phone": "+1-555-0113", "name": "Bot 13", "title": "Climate VC partner", "company": "Briefcase AI",
        "source": "sms", "step": "ready", "event_key": "name:merryshipmas", "event_label": "Merry Shipmas",
        "role": "investor", "tags": ["climate", "fintech", "ai"], "wants_roles": ["founder"], "match_everyone": False,
    }
    last = onboard(client, "web-online-v5", "Merry Shipmas", "founder building climate software")
    assert last[-1] == "You're in! 1 demo profile fits you at Merry Shipmas, and real people will show up as they join. Want to see them?"
    top = web(client, "web-online-v5", "yes")
    assert "Bot 13, Climate VC partner at Briefcase AI (demo)" in top
    assert list_only(top).splitlines()[-1].startswith("These are demo profiles")  # no "How to meet" for demos
    # Shared pool: a texter at the same event finds the browser tester (a founder) too.
    for t in ("hi", "Merry Shipmas", "Kim", "ml engineer at a startup", "Acme", "skip", "climate", "founders"):
        text_in(client, "+14155550150", t)
    assert client.sent[-1][0] == "+14155550150" and client.sent[-1][1].startswith("You're in!\nYour match")


def test_page_counts_unique_texters(client):
    text_in(client, "+14155550101", "hi")
    text_in(client, "+14155550101", "Merry Shipmas")
    text_in(client, "+14155550102", "hi")
    web(client, "web-notatexter", "hi")
    assert "2 people have texted Kinnect across all events · " in client.get("/").text


def test_progress_counts_the_seven_questions(client):
    sid = "web-progress-v6"
    steps = []
    for t in ("START", "Merry Shipmas", "Sam", "founder building climate software", "Acme", "skip", "climate", "investors"):
        steps.append(brain(client, sid, t)["progress"])
    assert steps == [{"step": n, "total": 7} for n in range(1, 8)] + [None]
    # "Not sure" keeps them on question 1.
    brain(client, "web-progress-v6b", "hi")
    assert brain(client, "web-progress-v6b", "not sure")["progress"] == {"step": 1, "total": 7}


def test_tester_sits_right_under_the_hero(client):
    html = client.get("/").text
    assert html.index('id="try"') < html.index('class="card apps"') < html.index('id="how"')
    assert "Built for Merry Shipmas" in html and "Supabase Builder Day" not in html


def test_mixed_real_and_demo_counts_only_people():
    from app.brain import you_are_in

    assert you_are_in(3, "X", demo_people=1) == "You're in! 2 people at X match you, plus demo profiles. Want the list?"
    assert you_are_in(2, "X", demo_people=1) == "You're in! 1 person at X matches you, plus demo profiles. Want the list?"
    assert you_are_in(4, "X", demo_people=4) == (
        "You're in! 4 demo profiles fit you at X, and real people will show up as they join. Want to see them?"
    )
    # Real people below the bar are named first, so the count matches MATCHES.
    assert you_are_in(4, "X", demo_people=4, others=3) == (
        "You're in! No strong fit at X yet, but 3 others are here, plus demo profiles. Want to see who? Reply YES."
    )


def test_real_people_rank_above_demo_attendees():
    from app.matching import rank

    me = {"role": "ai engineer", "tags": ["chess", "fine tuning"], "wants_roles": ["ai engineer"]}
    demo = {"phone": "+1-555-0112", "role": "ai engineer", "tags": ["chess", "fine tuning"], "wants_roles": ["ai engineer"]}
    person = {"phone": "+14155550111", "role": "ml engineer", "tags": ["rag"], "wants_roles": ["founder"]}
    bot = {"phone": "+1-555-0200", "role": "founder", "tags": [], "wants_roles": [], "match_everyone": True}
    ranked = rank(me, [bot, demo, person])
    assert [c["phone"] for c in ranked] == ["+14155550111", "+1-555-0112", "+1-555-0200"]
    assert ranked[1]["score"] > ranked[0]["score"]  # the demo fits better, but people come first


def test_done_message_agrees_with_matches_when_only_demos_clear_the_bar(client):
    """Review: "4 demo profiles fit you", then MATCHES said "No strong fit yet"
    and listed real people. The done message now names those people first."""
    store = client.app_state.store
    store.people["+1-555-0113"] = {
        "id": "bot-13", "phone": "+1-555-0113", "name": "Bot 13", "title": "Climate VC partner", "company": "Briefcase AI",
        "source": "sms", "step": "ready", "event_key": "name:merryshipmas", "event_label": "Merry Shipmas",
        "role": "investor", "tags": ["climate", "fintech", "ai"], "wants_roles": ["founder"], "match_everyone": False,
    }
    store.people["+14155550177"] = {
        "id": "real-77", "phone": "+14155550177", "name": "Smty", "title": "Chef", "company": "Diner",
        "source": "sms", "step": "ready", "event_key": "name:merryshipmas", "event_label": "Merry Shipmas",
        "role": "chef", "tags": ["cooking"], "wants_roles": ["chef"], "match_everyone": False,
    }
    last = onboard(client, "web-review-v8", "Merry Shipmas", "founder building climate software")
    assert last[-1] == ("You're in! No strong fit at Merry Shipmas yet, but 1 other person is here, "
                        "plus demo profiles. Want to see who? Reply YES.")
    top = web(client, "web-review-v8", "yes")
    assert top.startswith("No strong fit at Merry Shipmas yet") and "Smty" in top and "Bot 13" in top
