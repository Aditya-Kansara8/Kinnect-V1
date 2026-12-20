"""People at the event who don't clear the bar are still shown when nobody does."""

from app import brain

from app.brain import FIRST_AT_EVENT
from tests.test_app import client, onboard, web  # noqa: F401  (fixture)


def test_no_strong_fit_still_shows_who_is_there(client):
    # A product designer and a VC partner: no shared tags, no role fit either way.
    onboard(client, "web-weak0001", "Merry Shipmas", "product designer", name="Priya", company="Optum")
    last = onboard(client, "web-weak0002", "MerryShipmas", "climate vc partner", name="Adi", company="Xyz")
    assert last[-1] == "You're in! No strong fit at Merry Shipmas yet, but 1 other person is here. Want to see who? Reply YES."
    assert client.app_state.store.people["web-weak0002"]["step"] == "waiting"
    top = web(client, "web-weak0002", "yes")
    assert top.startswith("No strong fit at Merry Shipmas yet, but here's who's there:\n1. Priya, Product designer at Optum")
    assert client.app_state.store.people["web-weak0002"]["step"] == "waiting"  # still waiting for a real fit


def test_first_only_when_alone(client):
    last = onboard(client, "web-alone001", "Lonely Meetup", "product designer")
    # Browser testers have no phone, so they're told to check back, not promised a text.
    assert last[-1] == brain.FIRST_AT_EVENT_WEB.format(event="Lonely Meetup")
