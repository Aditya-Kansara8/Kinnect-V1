"""v13: a LinkedIn texted back reaches a browser tester's dashboard."""

import pytest

from tests.test_app import client, onboard, text_in, web  # noqa: F401 (fixture)
from tests.test_v8 import token_of


def _ask_ron(client, phone, web_id):
    for t in ("hi", "lu.ma/li13", "Ron", "founder building climate software", "IBM", "skip", "stuff", "people"):
        text_in(client, phone, t)
    onboard(client, web_id, "lu.ma/li13", "founder building climate software", name="Rick")
    web(client, web_id, "DASHBOARD")
    rick = token_of(client, web_id)
    ron = [p for p in client.get(f"/api/me/{rick}").json()["people"] if p["name"] == "Ron"][0]
    client.post(f"/api/me/{rick}/linkedin-request", json={"person_id": ron["id"]})
    return rick


@pytest.mark.parametrize("reply", [
    "linkedin.com/in/ron-ibm",
    "www.linkedin.com/in/ron-ibm/",
    "https://www.linkedin.com/in/ron-ibm",
    "here you go: linkedin.com/in/ron-ibm",
    "LINKEDIN linkedin.com/in/ron-ibm",
])
def test_texted_link_reaches_the_web_requester(client, reply):
    phone = "+1415555" + str(abs(hash(reply)) % 10000).zfill(4)
    rick = _ask_ron(client, phone, "web-rick" + str(abs(hash(reply)) % 100000).zfill(5))
    text_in(client, phone, reply)
    replies = [t["text"] for t in client.app_state.store.turns if t["phone"] == phone and t["direction"] == "out"]
    assert replies[-1] == "Shared your LinkedIn with Rick."
    ron = [p for p in client.get(f"/api/me/{rick}").json()["people"] if p["name"] == "Ron"][0]
    assert ron["linkedin"] == {"status": "shared", "url": "https://www.linkedin.com/in/ron-ibm"}


def test_linkedin_command_still_asks_by_number(client):
    onboard(client, "web-ask13a01", "lu.ma/li13b", "climate vc partner", name="Priya")
    onboard(client, "web-ask13b01", "lu.ma/li13b", "founder building climate software")
    web(client, "web-ask13b01", "yes")
    assert web(client, "web-ask13b01", "LINKEDIN 1").startswith("Asked Priya")


def test_dashboard_refreshes_itself():
    from pathlib import Path
    page = (Path(__file__).parent.parent / "app" / "dashboard.html").read_text()
    assert "setInterval(refresh" in page
    assert "shared their LinkedIn with you." in page


def test_sample_profile_sees_matches_but_nobody_sees_it(client):
    onboard(client, "web-real14a01", "Merry Shipmas", "climate vc partner", name="Priya")
    replies = onboard(client, "web-sample-abc123", "Merry Shipmas", "founder building climate software", name="Sam")
    assert replies[-1].startswith("You're in!\nYour match") and "Priya" in replies[-1]
    # Priya never sees Sam, and nobody is told about Sam.
    assert "Sam" not in web(client, "web-real14a01", "MATCHES")
    assert not [t for t in client.app_state.store.turns
                if t["phone"] == "web-real14a01" and "New match" in t["text"]]


def test_organizer_ignores_sample_profiles():
    from app import organizer
    rows = [{"phone": "web-sample-x1", "step": "ready", "source": "web"},
            {"phone": "web-real01", "step": "ready", "source": "web"}]
    assert organizer.stats(rows, "E")["attendees"] == 1


def test_page_has_sample_button():
    from pathlib import Path
    page = (Path(__file__).parent.parent / "app" / "dashboard.html").parent.joinpath("page.html").read_text()
    assert "Try with a sample profile" in page and '"web-sample-"' in page


def test_who_you_want_ranks_first():
    """Sam (ML engineer) wants founders. An ML engineer who shares chess and wants
    ML engineers used to outrank a founder; now the founder comes first."""
    from app.matching import rank
    sam = {"id": "s", "role": "ML engineer", "wants_roles": ["founders"], "tags": ["chess", "voice ai"]}
    rick = {"id": "r", "phone": "web-r", "role": "ML engineer", "wants_roles": ["ML engineers"],
            "tags": ["chess", "voice ai"], "similarity": 0.9}
    tess = {"id": "t", "phone": "web-t", "role": "Founder", "wants_roles": ["designers"], "tags": ["climate"],
            "similarity": 0.3}
    assert [m["id"] for m in rank(sam, [rick, tess])] == ["t", "r"]


def test_match_lines_ask_for_varied_openers():
    from app.llm import MATCH_SYSTEM
    assert "the app adds that itself" in MATCH_SYSTEM and "Vary the openers" in MATCH_SYSTEM


def test_no_exact_fit_asks_then_shows_loose_fits_with_a_yes_button(client):
    from app import brain
    onboard(client, "web-ml17a0001", "lu.ma/v17", "ml engineer at a startup", name="Ravi")
    r = client.post("/api/brain", json={"phone": "web-des17a001", "text": "hi"})
    for t in ("lu.ma/v17", "Dee", "product designer", "Acme", "skip", "stuff"):
        r = client.post("/api/brain", json={"phone": "web-des17a001", "text": t})
    r = client.post("/api/brain", json={"phone": "web-des17a001", "text": "investors"}).json()
    if r["reply"].startswith("You're in! Nobody"):
        assert r["suggestions"][0] == "Yes"
        shown = web(client, "web-des17a001", "yes")
        assert shown.startswith(brain.NO_EXACT_HEADER.format(event="lu.ma/v17"))


def test_strong_list_offers_more_with_a_button(client):
    onboard(client, "web-inv17b001", "lu.ma/v17b", "climate vc partner", name="Priya")
    onboard(client, "web-ml17b0001", "lu.ma/v17b", "ml engineer at a startup", name="Ravi")
    for t in ("hi", "lu.ma/v17b", "Sam", "founder building climate software", "Acme", "skip", "stuff"):
        web(client, "web-fnd17b001", t)
    r = client.post("/api/brain", json={"phone": "web-fnd17b001", "text": "people"}).json()
    assert r["reply"].startswith("You're in!\nYour match at lu.ma/v17b:")
    assert "Reply MORE" in r["reply"] and r["suggestions"][0] == "MORE"
    assert "2. Ravi" in web(client, "web-fnd17b001", "MORE")


def test_duplicate_profiles_show_once():
    from app.followups import _dedupe
    a = {"id": "1", "name": "Omar", "title": "ML engineer", "company": "Acme"}
    b = {"id": "2", "name": "Omar", "title": "ML engineer", "company": "Acme"}
    c = {"id": "3", "name": "Omar", "title": "Founder", "company": "Acme"}
    assert [p["id"] for p in _dedupe([a, b, c])] == ["1", "3"]


def test_linkedin_notes_have_no_em_dashes():
    from app.llm import _no_dashes
    assert "\u2014" not in _no_dashes("Great meeting you \u2014 loved the chat\u2014really.")


def test_list_says_how_it_is_ranked():
    from pathlib import Path
    from app import brain
    assert "ranked by who you asked to meet, then shared interests" in brain.RANKED_HEADER
    assert "ranked by who you asked to meet" in Path("app/page.html").read_text()
    assert "Ranked by who you asked to meet, then shared interests." in Path("app/dashboard.html").read_text()


def test_sample_run_has_skip_and_no_stray_yes():
    from pathlib import Path
    page = Path("app/page.html").read_text()
    assert 'id="skip-sample"' in page and "Skip to matches" in page
    assert '"Founders", "YES"' not in page  # the list shows after the last answer; YES only when asked
    assert "/Reply YES/i.test" in page


def test_who_you_wanted_uses_their_real_title():
    from app.llm import honest_copy
    me = {"tags": ["rag", "evals"], "wants_roles": ["ml engineer"], "role": "data engineer"}
    omar = {"name": "Omar", "title": "ML engineer", "role": "ml engineer", "tags": ["rag"]}
    why, opener = honest_copy(me, omar, "They're a founder, who you wanted to meet, and you both work on RAG.",
                              "Hey, you work on RAG too\u2014how are you tackling evals?")
    assert why.startswith("They're an ML engineer, who you wanted to meet.")
    assert "founder" not in why
    assert "\u2014" not in opener and "rag" in opener.lower()


def test_made_up_shared_interest_is_replaced():
    from app.llm import honest_copy
    me = {"tags": ["rag"], "wants_roles": ["founder"]}
    tim = {"title": "ML Engineer", "role": "ml engineer", "tags": ["chess", "rag"]}
    why, opener = honest_copy(me, tim, "You both love chess.", "Do you play chess too?")
    assert "chess" not in why and "chess" not in opener.lower()
    assert "wanted to meet" not in why  # Tim isn't who they asked for


def test_no_claim_of_wanted_when_not_wanted():
    from app.llm import honest_copy
    me = {"tags": ["rag"], "wants_roles": ["founder"]}
    priya = {"title": "AI Engineer", "role": "ai engineer", "tags": ["rag"]}
    why, _ = honest_copy(me, priya, "You're a data engineer who wanted to meet an ML engineer.", "Hi?")
    assert "wanted" not in why and "rag" in why.lower()


def test_start_has_no_edit_pencil(client):
    r = client.post("/api/brain", json={"text": "START", "phone": "web-pencilstart01"}).json()
    assert r["answered"] is None


def test_they_both_becomes_you_both():
    from app.llm import honest_copy
    me, other = {"tags": ["chess"]}, {"title": "Analyst", "tags": ["chess"]}
    assert honest_copy(me, other, "They both enjoy chess.", "Chess?")[0] == "You both enjoy chess."


def test_reset_clears_met_notes_and_sent_asks(client):
    rick = _ask_ron(client, "+14155557001", "web-rickreset01")
    store = client.app_state.store
    me = store.people["web-rickreset01"]
    ron_id = next(p["id"] for p in store.people.values() if p.get("name") == "Ron")
    import asyncio
    asyncio.run(store.save_memo({"person_id": me["id"], "matched_person_id": ron_id, "transcript": "x",
                                 "summary": "s", "linkedin_note": "Hi Ron\u2014great"}))
    assert client.get(f"/api/me/{rick}").json()["met"][0]["linkedin_note"] == "Hi Ron, great"  # old dashes cleaned
    web(client, "web-rickreset01", "RESET")
    assert not [k for k in store.memos if k[0] == me["id"]]
    assert not [r for r in store.li_requests if r["requester_id"] == me["id"]]


def test_dashboard_hides_bots_when_a_real_person_fits(client):
    import asyncio
    from tests.test_demo_bots import BotLLM, seed_demo_bots
    asyncio.run(seed_demo_bots(client.app_state.store, BotLLM()))
    onboard(client, "web-vcfit0001", "lu.ma/brunch", "climate vc partner", name="Priya")
    onboard(client, "web-grfit0001", "lu.ma/brunch", "founder building climate software", name="Grace")
    web(client, "web-grfit0001", "DASHBOARD")
    people = client.get(f"/api/me/{token_of(client, 'web-grfit0001')}").json()["people"]
    assert any(p["name"] == "Priya" for p in people) and not any(p["demo"] for p in people)


def test_more_is_listed_and_hinted():
    from pathlib import Path
    page = Path("app/page.html").read_text()
    assert "<kbd>MORE</kbd>" in page
    assert "texted Kinnect across all events" in Path("app/main.py").read_text()


def test_dashboard_chat_follows_the_question_and_example_is_current():
    from pathlib import Path
    dash = Path("app/dashboard.html").read_text()
    assert 'data.suggestions || []' in dash and "input.placeholder = data.placeholder || DEFAULT_HINT" in dash
    assert "await load();" in dash
    page = Path("app/page.html").read_text()
    assert "Want the list?" not in page and 'under "Bots for demo"' not in page
    assert "Want more? 3 more who you asked to meet. Reply MORE." in page


def test_dashboard_greeting_waits_for_setup_state():
    from pathlib import Path
    dash = Path("app/dashboard.html").read_text()
    assert "load().then(greet);" in dash
    assert "You haven't finished setting up yet." in dash and 'showChips(["RESET"])' in dash
