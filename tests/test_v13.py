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
    assert "1 person" in replies[-1] or "match you" in replies[-1]
    assert "Priya" in web(client, "web-sample-abc123", "yes")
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
    assert "who_you_want" in MATCH_SYSTEM and "Vary the openers" in MATCH_SYSTEM
