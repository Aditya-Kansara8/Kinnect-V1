import asyncio

import pytest

from app.events import parse_event
from app.llm import LLM, fallback_profile, profile_text, _clean_profile
from app.config import Settings
from app.matching import MATCH_MIN_SCORE, rank, role_fit, role_matches, score, tag_overlap
from app.redact import redact_text


def test_role_matches_plurals_and_specifics():
    assert role_matches("ml engineer", ["engineers"])
    assert role_matches("investor", ["vc investor"]) or role_matches("vc investor", ["investors"])
    assert role_matches("vc investor", ["investors"])
    assert not role_matches("designer", ["engineers", "founders"])
    assert not role_matches("", ["founder"])


def test_role_fit_both_ways():
    founder = {"role": "founder", "wants_roles": ["investor"]}
    investor = {"role": "investor", "wants_roles": ["founder"]}
    engineer = {"role": "engineer", "wants_roles": ["founder"]}
    assert role_fit(founder, investor) == 1.0
    assert role_fit(founder, engineer) == 0.5   # engineer wants founders, founder doesn't want engineers
    assert role_fit(investor, engineer) == 0.0


def test_tag_overlap_is_jaccard():
    assert tag_overlap(["climate", "AI", "saas"], ["ai", "Climate", "art"]) == pytest.approx(2 / 4)
    assert tag_overlap([], ["a"]) == 0.0


def test_score_weights():
    me = {"role": "founder", "wants_roles": ["investor"], "tags": ["a", "b"]}
    other = {"role": "investor", "wants_roles": ["founder"], "tags": ["a", "b"], "similarity": 0.5}
    assert score(me, other) == pytest.approx(0.5 * 1 + 0.3 * 1 + 0.2 * 0.5)
    other["similarity"] = -0.4  # cosine can be negative; clamp to 0
    assert score(me, other) == pytest.approx(0.8)


def test_rank_filters_and_orders():
    me = {"role": "founder", "wants_roles": ["investor"], "tags": ["climate"]}
    cands = [
        {"id": "weak", "role": "designer", "wants_roles": [], "tags": [], "similarity": 0.9},
        {"id": "best", "role": "investor", "wants_roles": ["founder"], "tags": ["climate"], "similarity": 0.1},
        {"id": "ok", "role": "engineer", "wants_roles": ["founder"], "tags": [], "similarity": 0.3},
    ]
    ranked = rank(me, cands)
    assert [c["id"] for c in ranked] == ["best", "ok"]
    assert all(c["score"] >= MATCH_MIN_SCORE for c in ranked)


@pytest.mark.parametrize("text,key,label", [
    ("https://lu.ma/ai-night?tk=abc", "luma:ai-night", "lu.ma/ai-night"),
    ("going to luma.com/AI-Night!", "luma:ai-night", "lu.ma/AI-Night"),
    ("AI Builders Night!", "name:aibuildersnight", "AI Builders Night"),
    ("MerryShipmas", "name:merryshipmas", "MerryShipmas"),
    ("merry shipmas", "name:merryshipmas", "merry shipmas"),
    ("https://partiful.com/e/xyz", "url:partiful.com/e/xyz", "partiful.com/e/xyz"),
])
def test_parse_event(text, key, label):
    k, l, _ = parse_event(text)
    assert (k, l) == (key, label)


def test_parse_event_empty():
    assert parse_event("  !! ") is None


def test_clean_profile_enforces_shape():
    good = _clean_profile({"role": "Founder", "tags": ["AI", "ai", "climate", "saas", "x", "y", "z", "w"], "wants_roles": ["Investor"]})
    assert good == {"role": "founder", "tags": ["ai", "climate", "saas", "x", "y", "z"], "wants_roles": ["investor"]}
    assert _clean_profile({"role": "founder", "tags": ["ai"], "wants_roles": ["x"]}) is None
    assert _clean_profile({"role": "founder", "tags": ["a", "b", "c"], "wants_roles": []})["wants_roles"] == []


def test_llm_without_key_falls_back():
    llm = LLM(Settings("", "", "", "", "", ""))
    prof = asyncio.run(llm.extract_profile({"what_they_do": "Designer at Figma", "interests": "type, maps and music", "wants": "founders or engineers"}))
    assert prof == {"role": "designer", "tags": ["type", "maps", "music"], "wants_roles": ["founders", "engineers"]}
    assert asyncio.run(llm.embed("x")) is None
    lines = asyncio.run(llm.why_lines({"tags": ["ai"], "wants_roles": ["founder"]}, [{"role": "engineer", "tags": ["ai"]}]))
    assert lines == ["You're both into ai."]
    assert profile_text(prof) == "Role: designer. Interests: type, maps, music. Wants to meet: founders, engineers."


def test_fallback_profile_handles_empty():
    assert fallback_profile({})["role"] == "attendee"


def test_redact_keeps_non_names():
    assert redact_text("I'm a designer") == "I'm a designer"
    assert redact_text("Hi, my name is Ana") == "Hi, my name is [name]"


def test_related_roles_fit():
    from app.matching import MATCH_MIN_SCORE, role_matches, score

    assert role_matches("ai engineer", ["ml engineer"])
    assert role_matches("machine learning engineer", ["AI engineers"])
    assert role_matches("software developer", ["software engineer"])
    assert not role_matches("analytics lead", ["ai engineer"])

    # The live Merry Shipmas case: AK should now match Priya and Smty.
    ak = {"role": "ml engineer", "tags": ["ml", "ai", "model training", "fine tuning", "weights"],
          "wants_roles": ["ml engineer", "software engineer", "ai researcher"]}
    priya = {"role": "ai engineer", "tags": ["rag", "gen ai", "backend dev"], "wants_roles": ["project architect"]}
    smty = {"role": "analytics lead", "tags": ["rag", "pyvector", "chess", "vibe coding"], "wants_roles": ["ai engineer"]}
    assert score(ak, priya) >= MATCH_MIN_SCORE
    assert score(ak, smty) >= MATCH_MIN_SCORE
    assert score(ak, priya) == score(priya, ak)
