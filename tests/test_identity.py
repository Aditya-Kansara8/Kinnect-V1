"""Name, title and company: earlier signups are asked next time they text; display rules."""

from app.brain import ASK_COMPANY, UPDATE_DONE, UPDATE_NAME
from app.people import clean_company, clean_name, clean_title, describe
from tests.test_app import FakeLLM, PROFILES, client, text_in, web  # noqa: F401 (fixture)


def old_profile(store, phone, role, tags, wants, event="lu.ma/demo", step="ready"):
    """A finished profile as it looked before names existed."""
    store.people[phone] = {
        "id": f"id-{phone}", "phone": phone, "source": "sms", "step": step,
        "event_key": "luma:demo", "event_label": event, "what_they_do": f"{role} somewhere",
        "interests_raw": "x", "wants_raw": "y", "role": role, "tags": tags, "wants_roles": wants,
        "embedding": [0.9, 0.1, 0],
    }


def last(client, phone):
    return [t for p, t in client.sent if p == phone][-1]


def test_earlier_signup_is_asked_then_profile_rebuilt(client):
    store = client.app_state.store
    old_profile(store, "+14155550001", "investor", ["climate", "ai", "saas"], ["founder"])

    text_in(client, "+14155550001", "MATCHES")
    assert last(client, "+14155550001") == UPDATE_NAME
    text_in(client, "+14155550001", "Priya Shah")
    assert last(client, "+14155550001") == "Nice to meet you, Priya! What's your current title?"
    text_in(client, "+14155550001", "Climate VC partner")
    assert last(client, "+14155550001") == ASK_COMPANY
    text_in(client, "+14155550001", "Ledgerly")
    assert last(client, "+14155550001") == UPDATE_DONE

    row = store.people["+14155550001"]
    assert (row["name"], row["title"], row["company"], row["asking"]) == (
        "Priya Shah", "Climate VC partner", "Ledgerly", None)
    assert row["step"] == "ready"
    assert client.app_state.llm.last_answers["title"] == "Climate VC partner"
    assert row["profile_text"].startswith("Role: investor. Title: Climate VC partner at Ledgerly.")
    text_in(client, "+14155550001", "MATCHES")
    assert last(client, "+14155550001") == "No one who fits at lu.ma/demo yet. I'll text you as soon as someone does."


def test_earlier_signup_still_matches_and_shows_role_until_updated(client):
    store = client.app_state.store
    old_profile(store, "+14155550002", "investor", ["climate", "ai", "saas"], ["founder"])
    for t in ("hi", "lu.ma/demo", "Grace Liu", "founder building climate software", "Tabletalk", "skip", "x", "y"):
        text_in(client, "+14155550003", t)
    assert last(client, "+14155550003") == "You're in! 1 person at lu.ma/demo matches you. Want your match?"
    text_in(client, "+14155550003", "yes")
    assert last(client, "+14155550003").splitlines()[:2] == ["Your match at lu.ma/demo:", "1. Investor: why-investor"]
    # The older signup got a heads-up with the newcomer's name, title and company.
    assert last(client, "+14155550002") == (
        "New match at lu.ma/demo: Grace, Founder building climate software at Tabletalk, why-founder. "
        "Reply MATCHES to see your list.")


def test_matches_during_update_repeats_the_question(client):
    store = client.app_state.store
    old_profile(store, "+14155550004", "investor", ["a", "b", "c"], ["founder"])
    text_in(client, "+14155550004", "hello")
    text_in(client, "+14155550004", "MATCHES")
    assert last(client, "+14155550004") == "First, what's your name?"
    assert store.people["+14155550004"].get("name") is None


def test_legacy_role_step_jumps_to_name(client):
    store = client.app_state.store
    store.people["+14155550005"] = {"id": "x5", "phone": "+14155550005", "source": "sms", "step": "role",
                                    "event_key": "luma:demo", "event_label": "lu.ma/demo"}
    text_in(client, "+14155550005", "I build robots")
    assert last(client, "+14155550005") == UPDATE_NAME
    assert store.people["+14155550005"]["step"] == "name"


def test_cleaning_never_keeps_phone_numbers_or_emails():
    assert clean_name("hey I'm Priya Shah") == "Priya Shah"
    assert clean_name("my name is Leo, +1 415 555 0199") == "Leo"
    assert clean_name("4155550199") is None
    assert clean_title("I'm an ML Engineer") == "ML Engineer"
    assert clean_company("I work at Ledgerly") == "Ledgerly"
    assert clean_company("at ledgerly, priya@ledgerly.com") == "Ledgerly"


def test_describe():
    assert describe({"name": "Priya Shah", "title": "ML Engineer", "company": "Ledgerly", "phone": "+14155550100"}) == (
        "Priya, ML Engineer at Ledgerly")
    assert describe({"name": "Priya", "title": "ML Engineer", "phone": "+1415"}) == "Priya, ML Engineer"
    assert describe({"role": "vc investor", "phone": "+1415"}) == "VC investor"
    assert describe({"name": "Bot 4", "title": "Founder", "company": "Tabletalk", "phone": "+1-555-0103"}) == (
        "Bot 4, Founder at Tabletalk (demo)")
