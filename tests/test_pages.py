"""Landing page and /qr page."""

import io
import re
from pathlib import Path

import segno

from tests.test_app import client  # noqa: F401 (fixture)

QR_FILE = Path(__file__).resolve().parent.parent / "app" / "static" / "qr-start.svg"
PAYLOAD = "sms:+14152945508?&body=START"


def test_landing_page_sections(client):
    page = client.get("/").text
    for text in [
        "Meet the right people in the room at your next event, <span class=\"hl\">over text.</span>",
        "Matchmaking for in-person events", "Only for in-person events.", "Skip the awkward small talk",
        "Text START",
        "Works in the app you already use",
        "iMessage", "Android Messages", "Any SMS app",
        "No app to download. No signup.",
        "How it works", "Answer seven quick questions", "Get your list",
        "1. Priya, ML Engineer at Ledgerly:</b> They're an ML engineer, who you wanted to meet. You both work on RAG.",
        "<kbd>MATCHES</kbd>", "<kbd>RESET</kbd>", "<kbd>START</kbd>",
        "Your number is never shared, and Kinnect never texts anyone for you.",
        "Then find them in the room",
        "Kinnect is typing…", "function showTyping()",
        "Try it in the browser", "Can't text a US number? Try it right here.",
        "Built for Merry Shipmas",
        "Scan to start on your phone.",
    ]:
        assert text in page, text
    # Browser demo hooks the script relies on are all still there.
    for id_ in ("log", "tester", "msg", "send", "reset"):
        assert f'id="{id_}"' in page
    assert "four quick questions" not in page
    assert "{{" not in page


def test_default_number_when_env_unset(client, monkeypatch):
    from app.config import load_settings

    monkeypatch.delenv("LINQ_NUMBER", raising=False)
    client.app_state.settings = load_settings()
    page = client.get("/").text
    assert 'href="sms:+14152945508?&amp;body=START"' in page
    assert "+1 (415) 294-5508" in page and 'data-number="+14152945508"' in page


def test_qr_page(client):
    r = client.get("/qr")
    assert r.status_code == 200
    assert "Text <span>START</span> to meet people here" in r.text
    assert "<svg" in r.text and "+1 (" in r.text
    assert "{{" not in r.text


def test_committed_qr_encodes_the_sms_link():
    """The SVG in the repo is exactly the QR for PAYLOAD (regenerate with scripts/make_qr.py)."""
    expected = io.BytesIO()
    segno.make(PAYLOAD, error="m", micro=False).save(
        expected, kind="svg", scale=1, border=4, dark="#0a0b10", light="#ffffff",
        xmldecl=False, svgns=True, title="QR code: text START to Kinnect", svgclass="qr",
        lineclass=None, omitsize=True,
    )
    assert QR_FILE.read_bytes() == expected.getvalue()
    assert re.search(r'viewBox="0 0 37 37"', QR_FILE.read_text())


def test_demo_hides_model_timing_but_credits_nebius(client):
    # Review: "hide the debug line 'Answered by Qwen... in 4227 ms'". Timing stays in the logs.
    html = client.get("/").text
    assert "NebiusModelBadge" not in html and "Answered by" not in html
    assert "Qwen on Nebius Token Factory" in html
    assert "Texting runs on Linq." in html and "Texting&nbsp;by&nbsp;Linq" in html


def test_demo_shows_an_example_match_before_typing(client):
    # Review: "show a tiny example of a finished intro card early".
    html = client.get("/").text
    assert html.index('id="log"') < html.index('id="example"') < html.index('id="tester"')
    assert "Open with:" in html[html.index('id="example"'):html.index('id="tester"')]
    assert "example.remove();" in html and "log.replaceChildren(example);" in html


def test_demo_draws_match_lists_as_cards(client):
    # Match lists get the site's card style in the browser; texts stay plain.
    html = client.get("/").text
    assert "function matchList(text)" in html and 'node("div", "ml-card"' in html
    assert "Open your dashboard" in html and ".ml-open {" in html
    # Names and lines go in with textContent, never as HTML.
    start = html.index("function matchList(text)")
    body = html[start:html.index("    return wrap;", start)]
    assert "innerHTML" not in body


def test_nav_links_the_organizer_view(client):
    html = client.get("/").text
    nav = html[html.index('<nav aria-label="Main">'):html.index("</nav>")]
    assert 'href="/organizer"' in nav and "Organizer view" in nav


def test_progress_sits_above_the_input_and_counts_down():
    from fastapi.testclient import TestClient
    from app.main import app
    page = TestClient(app).get("/").text
    assert page.index('id="progress"') > page.index('id="log"')
    assert page.index('id="progress"') < page.index('id="tester"')
    assert "more to your matches" in page
