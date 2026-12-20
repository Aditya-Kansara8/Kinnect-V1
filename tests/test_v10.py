"""v10: change answers in the chat (BACK while answering, EDIT once done), organizer view."""

from app import brain
from tests.test_app import client, onboard, web  # noqa: F401 (fixture)
from tests.test_v8 import finish_sms, texts_to


def person(client, sid):
    return client.app_state.store.people[sid]


def test_back_asks_the_previous_question(client):
    sid = "web-back0001"
    for t in ("hi", "Merry Shipmas", "Sam"):
        web(client, sid, t)
    assert person(client, sid)["step"] == "title"
    assert web(client, sid, "BACK") == brain.BACK_TO.format(question="What's your name?")
    assert web(client, sid, "Samira") == brain.ASK_TITLE.format(first="Samira")
    assert person(client, sid)["name"] == "Samira"
    web(client, "web-back0002", "hi")
    assert web(client, "web-back0002", "back").startswith("This is the first question.")
    assert web(client, sid, "edit").startswith("You can change answers once you're done.")


def test_edit_shows_profile_and_changes_one_answer(client):
    onboard(client, "web-edit0001", "Merry Shipmas", "founder building climate software")
    menu = web(client, "web-edit0001", "EDIT")
    assert menu.startswith("Your profile:\n1. Event: Merry Shipmas\n2. Name:")
    assert "5. LinkedIn: (none)" in menu and menu.endswith("Reply with a number to change it, or DONE to keep it.")
    assert web(client, "web-edit0001", "6") == brain.EDIT_ASK["interests"]
    assert web(client, "web-edit0001", "rag, chess") == brain.EDIT_SAVED.format(field="interests")
    row = person(client, "web-edit0001")
    assert row["interests_raw"] == "rag, chess" and row["asking"] is None and row["step"] in ("ready", "waiting")
    # Straight to a field, and DONE leaves everything as it was.
    assert web(client, "web-edit0001", "edit title") == brain.ASK_TITLE_PLAIN
    assert web(client, "web-edit0001", "product designer") == brain.EDIT_SAVED.format(field="title")
    row = person(client, "web-edit0001")
    assert row["what_they_do"].startswith("Product designer at") and row["role"] == "designer"
    web(client, "web-edit0001", "EDIT")
    assert web(client, "web-edit0001", "done") == brain.EDIT_KEPT
    web(client, "web-edit0001", "EDIT")
    assert web(client, "web-edit0001", "9") == brain.EDIT_WHICH


def test_edit_event_moves_you_and_asks_when_unsure(client):
    onboard(client, "web-edit0002", "Croissant Club", "founder building climate software")
    onboard(client, "web-edit0003", "Merry Shipmas", "climate vc partner")
    web(client, "web-edit0002", "EDIT 1")
    reply = web(client, "web-edit0002", "Merry Shipmas NYC")
    assert reply.startswith("Did you mean Merry Shipmas? Which event are you at?")
    assert web(client, "web-edit0002", "1") == brain.EDIT_SAVED.format(field="event")
    assert person(client, "web-edit0002")["event_key"] == "name:merryshipmas"
    assert web(client, "web-edit0002", "MATCHES").startswith("Your match at Merry Shipmas:")


def test_matches_during_edit_cancels_it(client):
    onboard(client, "web-edit0004", "Merry Shipmas", "founder building climate software")
    web(client, "web-edit0004", "EDIT")
    assert web(client, "web-edit0004", "MATCHES") != brain.EDIT_WHICH
    assert person(client, "web-edit0004")["asking"] is None


def test_edit_over_text_keeps_linkedin_out_of_the_log(client):
    finish_sms(client, "+14155550901", "founder building climate software", "Grace")
    for t in ("EDIT 5", "linkedin.com/in/grace-h"):
        from tests.test_app import text_in
        text_in(client, "+14155550901", t)
    assert texts_to(client, "+14155550901")[-1] == brain.EDIT_SAVED.format(field="LinkedIn")
    assert person(client, "+14155550901")["linkedin"] == "https://www.linkedin.com/in/grace-h"
    logged = [t["text"] for t in client.app_state.store.turns if t["phone"] == "+14155550901"]
    assert "linkedin.com/in/grace-h" not in " ".join(logged)


def test_ready_chips_include_edit(client):
    onboard(client, "web-edit0005", "Merry Shipmas", "founder building climate software")
    r = client.post("/api/brain", json={"text": "MATCHES", "phone": "web-edit0005"}).json()
    assert "EDIT" in r["suggestions"]
    r = client.post("/api/brain", json={"text": "EDIT", "phone": "web-edit0005"}).json()
    assert r["suggestions"] == ["Event", "Title", "Interests", "Who to meet", "Done"]


def test_organizer_counts_people_and_matches_without_names(client):
    store = client.app_state.store
    store.people["+1-555-0113"] = {
        "id": "bot-13", "phone": "+1-555-0113", "name": "Bot 13", "title": "Climate VC partner", "company": "B",
        "source": "sms", "step": "ready", "event_key": "name:merryshipmas", "event_label": "Merry Shipmas",
        "role": "investor", "tags": ["climate"], "wants_roles": ["founder"], "match_everyone": False,
    }
    onboard(client, "web-org00001", "Merry Shipmas", "founder building climate software")
    onboard(client, "web-org00002", "Merry Shipmas", "climate vc partner")
    onboard(client, "web-org00003", "Merry Shipmas", "product designer")
    finish_sms(client, "+14155550931", "founder building climate software", "Grace", event="Merry Shipmas")
    onboard(client, "web-org00004", "Croissant Club", "climate vc partner")  # another event
    web(client, "web-org00005", "hi")  # unfinished: not counted

    page = client.get("/organizer")
    assert page.status_code == 200 and "Merry Shipmas" in page.text
    d = client.get("/api/organizer", params={"event": "merry shipmas"}).json()
    assert (d["event"], d["attendees"], d["texted"], d["browser"], d["demo_profiles"]) == ("Merry Shipmas", 4, 1, 3, 1)
    # Both founders fit the investor and share interests with each other; the designer fits nobody.
    assert d["matches"] == 3 and d["matched_people"] == 3 and d["matched_share"] == 75 and d["per_person"] == 1.5
    assert {"name": "climate", "count": 3} in d["interests"]
    assert d["roles"] == [{"name": "Founder", "count": 2}]  # roles held by one person aren't listed
    raw = str(d)
    assert "Grace" not in raw and "+1415" not in raw and "web-org" not in raw


def test_organizer_falls_back_to_the_event_they_likely_mean(client):
    onboard(client, "web-org00010", "Merry Shipmas", "founder building climate software")
    d = client.get("/api/organizer", params={"event": "Merry Shipmas NYC"}).json()
    assert d["event"] == "Merry Shipmas" and d["attendees"] == 1
    empty = client.get("/api/organizer", params={"event": "Brand New Meetup"}).json()
    assert empty["attendees"] == 0 and empty["matches"] == 0 and empty["interests"] == []


def test_edit_icon_rewinds_to_that_question(client):
    sid = "web-pencil01"
    r = client.post("/api/brain", json={"text": "START", "phone": sid}).json()
    assert r["answered"] is None  # greetings and commands can't be edited
    r = client.post("/api/brain", json={"text": "Mary Shipmas", "phone": sid}).json()
    assert r["answered"] == "event"
    for t in ("Sam", "Founder"):
        client.post("/api/brain", json={"text": t, "phone": sid})
    assert person(client, sid)["step"] == "company"
    # Fix the event typo: back to that question, then on to the name again.
    r = client.post("/api/brain", json={"text": "Merry Shipmas", "phone": sid, "rewind": "event"}).json()
    assert r["answered"] == "event" and r["progress"]["step"] == 2
    assert person(client, sid)["event_label"] == "Merry Shipmas" and person(client, sid)["step"] == "name"
    # Can't jump ahead to a question not reached yet.
    r = client.post("/api/brain", json={"text": "founders", "phone": sid, "rewind": "wants"})
    assert r.status_code == 409 and person(client, sid)["step"] == "name"


def test_edit_icon_works_after_finishing(client):
    onboard(client, "web-pencil02", "Merry Shipmas", "founder building climate software")
    r = client.post("/api/brain", json={"text": "climate vc partner", "phone": "web-pencil02", "rewind": "title"}).json()
    assert r["answered"] == "title" and person(client, "web-pencil02")["step"] == "company"
    assert client.post("/api/brain", json={"text": "x", "phone": "web-pencil02", "rewind": "bogus"}).status_code == 409


def test_demo_page_has_edit_icon(client):
    html = client.get("/").text
    assert "function addEdit(msg, step)" in html and 'aria-label", "Edit this answer"' in html


def test_input_hint_follows_the_question(client):
    sid = "web-hint0001"
    hint = lambda t: client.post("/api/brain", json={"text": t, "phone": sid}).json()["placeholder"]  # noqa: E731
    assert hint("START") == "Event name or Luma link"
    assert hint("Merry Shipmas") == "Your name"
    assert hint("Sam") == "Your title, e.g. ML Engineer"
    assert hint("founder building climate software") == "Your company"
    assert hint("Acme") == "linkedin.com/in/you, or SKIP"
    assert hint("skip") == "e.g. RAG, chess, climate"
    assert hint("climate") == "e.g. founders, ML engineers"
    assert hint("investors") == "MATCHES, EDIT or DASHBOARD"
    assert hint("EDIT") == "A number from 1 to 7, or DONE"
    assert hint("2") == "Your name"


def test_start_at_the_event_question_is_not_an_event(client):
    sid = "web-startev01"
    web(client, sid, "START")
    for t in ("START", "hi", "Hello!", "hey"):
        assert web(client, sid, t) == brain.GREETING
        assert person(client, sid)["step"] == "event" and person(client, sid)["event_key"] is None
    assert web(client, sid, "Merry Shipmas") in (brain.ASK_NAME, "Got it: Merry Shipmas. What's your name?")


def test_organizer_page_links_back_home(client):
    html = client.get("/organizer").text
    assert '<a class="tag" href="/">' in html and "Back to Kinnect" in html
