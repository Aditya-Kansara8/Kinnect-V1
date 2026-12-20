"""The browser tester gives exactly the same replies as texting, for every path through the flow."""

import re

from app import brain

import pytest

from tests.test_app import client, text_in, web  # noqa: F401  (fixture)

FLOWS = {
    "full flow, demo matches, MATCHES": [
        "START", "Merry Shipmas", "Sam Lee", "founder building climate software", "Acme", "skip",
        "climate, saas", "investors", "yes", "MATCHES", "hello?",
    ],
    "not sure, then yes": ["hi", "idk", "yes", "Ana", "product designer", "Studio", "skip", "ux", "engineers", "yes"],
    "not sure, then no, then a name": ["hi", "not sure", "no", "Croissant Club", "Kai", "ml engineer at a startup",
                                       "Lab", "linkedin.com/in/kai-test", "robotics", "founders", "MATCHES"],
    "typo and luma link": ["hi", "Merry Shipma"],
    "luma link": ["hi", "https://luma.com/9t2p2jjs?tk=BvGMW2", "Jo"],
    "did you mean, NO keeps it": ["hi", "Merry Shipmas NYC", "No", "Lee"],
    "reset midway": ["hi", "Merry Shipmas", "Max", "RESET", "lu.ma/demo-night", "Max"],
    "matches before finishing": ["hi", "Merry Shipmas", "MATCHES"],
}


def _demo_world(store):
    """Demo bots that match everyone, plus a demo attendee at Merry Shipmas: both paths can see them."""
    store.people["+1-555-0200"] = {
        "id": "bot1", "phone": "+1-555-0200", "name": "Bot1", "title": "ML Engineer", "company": "Ledgerly",
        "source": "sms", "step": "ready", "match_everyone": True, "role": "ml engineer",
        "tags": ["ai"], "wants_roles": ["founder"],
    }
    store.people["+1-555-0113"] = {
        "id": "bot13", "phone": "+1-555-0113", "name": "Bot 13", "title": "Climate VC partner", "company": "Briefcase",
        "source": "sms", "step": "ready", "event_key": "name:merryshipmas", "event_label": "Merry Shipmas",
        "role": "investor", "tags": ["climate", "fintech", "ai"], "wants_roles": ["founder"], "match_everyone": False,
    }


@pytest.mark.parametrize("name", FLOWS)
def test_browser_replies_match_texting(client, name):
    from app.store import MemoryStore

    # Each path gets its own fresh database with the same demo profiles.
    client.app_state.store = MemoryStore()
    _demo_world(client.app_state.store)
    texts = FLOWS[name]
    n = list(FLOWS).index(name)
    phone, sid = f"+1415555{n:04d}", f"web-parity-{n:04d}"

    by_text = []
    for t in texts:
        before = len(client.sent)
        text_in(client, phone, t)
        mine = [m for to, m in client.sent[before:] if to == phone]
        assert len(mine) == 1, (t, mine)
        by_text.append(mine[0])

    client.app_state.store = MemoryStore()
    _demo_world(client.app_state.store)
    by_browser = [web(client, sid, t) for t in texts]
    # Each path has its own private dashboard link; everything else is identical.
    # Identical except the "I'll text you" promise: browser testers have no phone, so they're told to check back.
    web_only = {brain.FIRST_AT_EVENT_WEB.split("{event}")[1]: brain.FIRST_AT_EVENT.split("{event}")[1],
                brain.STILL_WAITING_WEB.split("{event}")[1]: brain.STILL_WAITING.split("{event}")[1]}

    def same(replies):
        out = []
        for r in replies:
            r = re.sub(r"/me/[\w-]+", "/me/<token>", r)
            for web, sms in web_only.items():
                r = r.replace(web, sms)
            out.append(r)
        return out
    assert same(by_browser) == same(by_text)
