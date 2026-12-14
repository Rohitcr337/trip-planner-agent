import json
from types import SimpleNamespace
from unittest.mock import patch

import backend.app.main as main_module
from backend.app.candidate_rules import stop_reasons
from backend.app.checks import check_preferences, run_checks
from backend.app.fake_model import build_candidate_pool
from backend.app.graph.nodes import _parse_and_validate_draft
from backend.app.itinerary import build_draft_prompt
from backend.app.schemas import TripRequest
from backend.app.trip_parser import (
    apply_preference_defaults, parse_rules, validate_complete_trip,
)


def _passage(section: str, text: str = "Guide text.") -> dict:
    return {
        "source_name": "Made-up guide",
        "source_url": "https://example.test/guide",
        "section": section,
        "text": text,
    }


def test_old_requests_keep_default_preferences():
    request = TripRequest.model_validate({
        "destination": "Jaipur",
        "days": 2,
        "budget": 10000,
        "interests": ["history"],
        "style": "relaxed",
    })
    assert request.with_children is False
    assert request.diet == "any"
    dumped = request.model_dump()
    assert dumped["with_children"] is False
    assert dumped["diet"] == "any"


def test_rules_parser_recognises_preference_phrases():
    cases = [
        (" vegetarian ", {"diet": "vegetarian"}),
        ("veg only", {"diet": "vegetarian"}),
        ("with kids", {"with_children": True}),
        ("with children", {"with_children": True}),
        ("family trip", {"with_children": True}),
    ]
    for text, expected in cases:
        proposal, _ = parse_rules(f"Trip to Jaipur for 2 days {text}")
        for field, value in expected.items():
            assert proposal[field] == value

    proposal, _ = parse_rules("Trip to Jaipur for 2 days")
    proposal = apply_preference_defaults(proposal)
    assert proposal["diet"] == "any"
    assert proposal["with_children"] is False


def test_parse_output_exposes_preference_defaults_and_complete_validation():
    proposal, _ = parse_rules("Trip to Jaipur for 2 days vegetarian with kids")
    proposal = apply_preference_defaults(proposal)
    assert proposal["diet"] == "vegetarian"
    assert proposal["with_children"] is True
    complete = validate_complete_trip({
        "destination": "Jaipur", "days": 2, "budget": 9000,
        "interests": ["food"], "style": "relaxed", "start_date": None,
        "avoid": [], "with_children": None, "diet": None,
    })
    assert complete["diet"] == "any"
    assert complete["with_children"] is False


def _candidate_pool_items():
    eat = _passage("Eat", "Food guide.")
    see = _passage("See", "Sight guide.")
    do = _passage("Do", "Activity guide.")
    return [
        {"name": "Chicken Corner", "description": "Chicken biryani and kebab", "kind_override": "food", "passage": eat},
        {"name": "Leaf Cafe", "description": "Vegetarian thali and dosa", "kind_override": "food", "passage": eat},
        {"name": "Neon Club", "description": "Nightclub with a DJ", "kind_override": "sight", "passage": do},
        {"name": "Children Park", "description": "Family park and zoo", "kind_override": "sight", "passage": see},
    ], [eat, see, do]


def test_candidate_pool_applies_diet_family_filters_and_family_ranking():
    items, passages = _candidate_pool_items()
    with patch("backend.app.fake_model._all_items", return_value=items), \
         patch("backend.app.fake_model._passage_items", return_value=[]), \
         patch("backend.app.fake_model._named_place_candidates", return_value=[]), \
         patch("backend.app.fake_model._valid_name", side_effect=lambda name, city: name), \
         patch("backend.app.fake_model._candidate_excerpt", side_effect=lambda item, all_passages: (item["description"], item["passage"])), \
         patch("backend.app.fake_model._normalise_excerpt", side_effect=lambda value: value), \
         patch("backend.app.fake_model._area_from_passage", return_value="Test Area"):
        pool = build_candidate_pool(
            passages, [], passages, "Jaipur", ["food"],
            diet="vegetarian", with_children=True,
        )
    names = [candidate["name"] for candidate in pool]
    assert "Chicken Corner" not in names
    assert "Neon Club" not in names
    assert names[0] == "Children Park"
    assert "Leaf Cafe" in names


def _draft(stops, days=1):
    return {"days": [{"day": index + 1, "stops": stop_list} for index, stop_list in enumerate(days and [stops] * days or [])]}


def _stop(name, kind="sight", notes="", excerpt=""):
    return {"name": name, "kind": kind, "notes": notes, "excerpt": excerpt, "area": "Test"}


def test_preferences_check_fails_meat_nightlife_and_extra_stops():
    request = {"diet": "vegetarian", "with_children": True}
    bad = _draft([
        _stop("Chicken House", "food", excerpt="Chicken biryani"),
        _stop("Neon Club", "sight", excerpt="Nightclub"),
    ])
    bad["days"][0]["stops"].append(_stop("Museum", "sight"))
    bad["days"][0]["stops"].append(_stop("Park", "sight"))
    result = check_preferences(bad, request)
    assert result.passed is False
    assert "meat" in result.reason
    assert "nightlife" in result.reason
    assert "capped at 3" in result.reason

    good = _draft([_stop("Leaf Cafe", "food", excerpt="Vegetarian thali"), _stop("Children Park", "sight", excerpt="Family park")])
    assert check_preferences(good, request).passed is True
    checks = run_checks({"draft": good, "request": request, "live_data": {}, "passages": []})
    assert any(item["name"] == "preferences" for item in checks)


def test_stop_reasons_are_lexicon_backed_and_never_label_vegetarian():
    request = {"interests": ["food", "family"], "with_children": True, "diet": "vegetarian"}
    reasons = stop_reasons(request, _stop("Children Park Cafe", "food", excerpt="Family park cafe with vegetarian thali"))
    assert "Good with children" in reasons
    assert "Matches food" in reasons
    assert all("vegetarian" not in reason.casefold() for reason in reasons)
    assert stop_reasons({"interests": [], "with_children": False, "diet": "any"}, _stop("Plain", "sight")) == []


def _candidate(candidate_id, name, kind, excerpt):
    return {
        "id": candidate_id, "name": name, "kind": kind, "description": excerpt,
        "excerpt": excerpt, "area": "Test", "passage_id": 1,
        "source": {"source_name": "Made-up guide", "source_url": "https://example.test/guide", "section": "See"},
    }


def _candidate_draft_state():
    candidates = [
        _candidate(1, "Leaf Cafe", "food", "Vegetarian thali and dosa"),
        _candidate(2, "Children Park", "sight", "Family park and zoo"),
        _candidate(3, "Museum", "sight", "City museum"),
        _candidate(4, "Lake View", "sight", "Lake viewpoint"),
        _candidate(5, "Market Walk", "activity", "Market stroll"),
        _candidate(6, "Garden", "sight", "Public garden"),
    ]
    return {
        "request": {
            "destination": "Jaipur", "days": 2, "budget": 9000,
            "interests": ["food", "family"], "style": "relaxed", "start_date": None,
            "avoid": [], "with_children": True, "diet": "vegetarian",
        },
        "passages": [_passage("See")],
        "live_data": {"costs": {"complete": True, "meal_budget": 100, "meal_mid": 100, "local_transport_per_day": 50, "typical_entry_fee_low": 10, "typical_entry_fee_high": 20, "stay_budget_per_night": 500, "stay_mid_per_night": 500}},
        "candidates": candidates,
        "fake_model": None,
    }


def test_draft_validation_adds_reasons_and_vegetarian_assumption():
    raw = json.dumps({"days": [
        {"day": 1, "stops": [{"candidate_id": 1, "outdoor": None, "notes": "Lunch."}]},
        {"day": 2, "stops": [{"candidate_id": 2, "outdoor": None, "notes": "Family morning."}]},
    ], "assumptions": []})
    draft, issues = _parse_and_validate_draft(raw, _candidate_draft_state())
    assert issues == []
    stops = [stop for day in draft["days"] for stop in day["stops"]]
    assert stops[0]["reasons"]
    assert "Matches food" in stops[0]["reasons"]
    assert "Good with children" in stops[1]["reasons"]
    assert "Our guides list few vegetarian-specific places here; check menus before you go." in draft["assumptions"]


def test_draft_prompt_states_preferences():
    state = {"request": {"destination": "Jaipur", "days": 1, "budget": 5000, "interests": ["food"], "style": "relaxed", "start_date": None, "avoid": [], "with_children": True, "diet": "vegetarian"}, "passages": [], "candidates": [], "live_data": {}}
    prompt = build_draft_prompt(state)
    assert "with children: yes" in prompt
    assert "diet: vegetarian" in prompt
    assert "avoid nightlife" in prompt


def test_plan_result_echoes_preferences(monkeypatch):
    request = TripRequest.model_validate({
        "destination": "Jaipur", "days": 1, "budget": 5000,
        "interests": ["food"], "style": "relaxed",
        "with_children": True, "diet": "vegetarian",
    })
    draft = {"city": "Jaipur", "days": [{"day": 1, "date": None, "stops": []}], "total_est_cost_inr": 0, "assumptions": []}
    update = {"draft_itinerary": {
        "draft": draft,
        "live_data": {"weather": {"available": False, "reason": "No forecast.", "days": []}, "costs": {}},
        "checks": [], "revisions": 0, "unresolved": [], "provider_info": {"name": "test"}, "trace": [], "passages": [_passage("See")],
    }}
    monkeypatch.setattr(
        main_module, "planning_graph",
        SimpleNamespace(stream=lambda *args, **kwargs: iter([update])),
    )
    events = list(main_module._planning_event_stream(request, demo=True))
    result_event = next(event for event in events if event.startswith("event: result"))
    payload = json.loads(result_event.split("data: ", 1)[1])
    assert payload["with_children"] is True
    assert payload["diet"] == "vegetarian"
