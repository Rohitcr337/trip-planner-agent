from backend.app.candidate_rules import EXCLUDE_NAME_WORDS, INTEREST_LEXICON, interest_coverage
from backend.app.fake_model import build_candidate_pool
from backend.app.graph.nodes import check_node, draft_node, revise_node
from unittest.mock import patch
import json


def _passage(name, description, section="See", source="Guide"):
    return {
        "text": f"- {name} — {description}",
        "section": section,
        "source_name": source,
        "source_url": f"https://example.test/{source.lower().replace(' ', '-')}",
    }


def _pool(passages, interests):
    return build_candidate_pool(passages, [], passages, "Jaipur", interests)


def _draft_state(candidates):
    passages = [
        {"text": candidate.get("description", candidate["excerpt"]), "section": candidate["source"]["section"],
         "source_name": candidate["source"]["source_name"], "source_url": candidate["source"]["source_url"]}
        for candidate in candidates
    ]
    return {
        "request": {"destination": "Jaipur", "days": 1, "budget": 100000,
                    "interests": ["history"], "style": "relaxed", "start_date": None},
        "passages": passages, "candidates": candidates, "candidate_issues": [],
        "candidate_issue_revision_done": False, "live_data": {}, "fake_model": None,
        "revisions": 0, "feedback": [],
    }


def _candidate_answer(ids):
    return json.dumps({"days": [{"day": 1, "stops": [
        {"candidate_id": value, "outdoor": None, "notes": "A useful short note."}
        for value in ids
    ]}], "assumptions": []})


def test_short_candidate_description_uses_longer_sentence_from_same_section():
    item = _passage("Amber Fort", "A fort.")
    supporting = {
        **item,
        "text": "Amber Fort stands above Amer and displays thick stone walls from several centuries.",
        "source_name": "History Guide",
        "source_url": "https://example.test/history",
    }
    candidate = _pool([item, supporting], ["history"])[0]
    assert candidate["excerpt"] == "stands above Amer and displays thick stone walls from several centuries."
    assert len(candidate["excerpt"].split()) >= 6
    assert candidate["source"]["source_name"] == "History Guide"


def test_candidate_with_no_six_word_support_keeps_an_empty_excerpt():
    candidate = _pool([_passage("Amber Fort", "Old fort.")], ["history"])[0]
    assert candidate["excerpt"] == ""


def test_duplicate_candidate_requests_only_one_replacement_revision():
    state = _draft_state([
        {"id": i, "name": f"Place {i}", "kind": "sight", "excerpt": f"Place {i} describes a distinct historical visitor site clearly.", "area": "Jaipur", "passage_id": i, "description": f"Place {i} describes a distinct historical visitor site clearly.", "source": {"source_name": f"Guide {i}", "source_url": f"https://example.test/{i}", "section": "See"}}
        for i in range(1, 7)
    ])
    state["candidates"][1]["excerpt"] = state["candidates"][0]["excerpt"]
    calls = []

    def response(prompt, **kwargs):
        calls.append(prompt)
        return _candidate_answer([1, 2])

    with patch("backend.app.graph.nodes.ask", side_effect=response):
        first_check = check_node(draft_node(state))
        revised = revise_node(first_check)
        second_check = check_node(revised)
    assert [stop["candidate_id"] for stop in second_check["draft"]["days"][0]["stops"]] == [1]
    assert sum(item["name"] == "candidate_selection" for item in first_check["checks"]) == 1
    assert all(item["name"] != "candidate_selection" for item in second_check["checks"])
    assert len(calls) == 2


def test_food_interest_promotes_food_named_items_from_other_sections():
    items = [
        _passage("Fort Aguada", "A historic fort with broad views across the coastline.", "See"),
        _passage("Panjim Thali Stalls", "Food stalls serve fresh thali, sweets and local meals each evening.", "See"),
    ]
    candidates = _pool(items, ["food"])
    stall = next(item for item in candidates if item["name"] == "Panjim Thali Stalls")
    assert stall["kind"] == "food"
    assert stall["source"]["section"] == "See"


def test_history_interest_excludes_non_attraction_shops_and_ranks_related_places():
    assert len(EXCLUDE_NAME_WORDS) >= 3
    items = [
        _passage("River Island", "A quiet island surrounded by water and trees.", "See"),
        _passage("Government Emporium", "The emporium sells regional souvenirs and handicrafts.", "See"),
        _passage("Amber Fort", "A historic fort with royal rooms, heritage art and old walls.", "See"),
    ]
    candidates = _pool(items, ["history", "culture", "sightseeing"])
    assert candidates[0]["name"] == "Amber Fort"
    assert all("emporium" not in item["name"].casefold() for item in candidates)


def test_interest_vocabulary_has_ten_categories_and_coverage_uses_stop_evidence():
    assert 8 <= len(INTEREST_LEXICON) <= 10
    assert interest_coverage(["history"], "Amber Fort", "sight", "Historic royal fort with heritage rooms.") == 1.0
    assert interest_coverage(["history"], "Baga Beach", "sight", "A sandy coastline.") == 0.0
