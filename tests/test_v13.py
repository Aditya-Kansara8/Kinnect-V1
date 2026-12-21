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
