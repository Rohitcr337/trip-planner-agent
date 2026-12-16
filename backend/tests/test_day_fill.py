import copy
from unittest.mock import patch

from backend.app import day_fill
from backend.app.day_fill import days_below_target, fill_short_days, target_stops_per_day
from backend.app.graph.build import build_planning_graph

COSTS = {
    "complete": True,
    "meal_budget": 100,
    "local_transport_per_day": 50,
    "typical_entry_fee_low": 400,
    "typical_entry_fee_high": 500,
    "stay_budget_per_night": 500,
    "stay_mid_per_night": 500,
}


def source(section="See"):
    return {"source_name": "Guide", "source_url": "https://example.test/guide", "section": section}


def stop(name, kind="sight", cost=400, slot="morning", candidate_id=None, excerpt=None):
    return {
        "name": name,
        "candidate_id": candidate_id,
        "area": "Old Town",
        "kind": kind,
        "outdoor": False,
        "passage_ids": [1],
        "notes": "",
        "time_slot": slot,
        "duration_minutes": 60 if kind == "food" else 90,
        "est_cost_inr": cost,
        "sources": [source()],
        "unverified": False,
        "excerpt": excerpt if excerpt is not None else f"{name} excerpt",
        "lat": None,
        "lon": None,
        "reasons": [],
    }


def draft(stops):
    return {
        "city": "Testville",
        "days": [{"day": 1, "date": None, "stops": stops}],
        "total_est_cost_inr": sum(item["est_cost_inr"] for item in stops),
        "assumptions": [],
    }


def candidate(candidate_id, name, kind="sight", **overrides):
    return {
        "id": candidate_id,
        "name": name,
        "kind": kind,
        "description": overrides.get("description", name),
        "excerpt": overrides.get("excerpt", f"{name} excerpt"),
        "area": "Old Town",
        "passage_id": 1,
        "source": source(overrides.get("section", "See")),
    }


def request(**overrides):
    value = {
        "destination": "Testville",
        "days": 1,
        "budget": 100000,
        "interests": ["history"],
        "style": "relaxed",
        "start_date": None,
        "avoid": [],
        "with_children": False,
        "diet": "any",
    }
    value.update(overrides)
    return value


def state(req, candidates):
    return {
        "request": req,
        "candidates": candidates,
        "live_data": {"costs": COSTS, "weather": {"available": False, "days": []}},
        "passages": [],
    }


def test_planning_graph_fills_short_days_before_locate_and_check():
    assert "fill_short_days" in build_planning_graph().nodes


def test_food_candidate_fills_evening_slot_when_food_interest_exists():
    req = request(interests=["food", "history"])
    plan = draft([
        stop("Amber Fort", "sight", 400, "morning", excerpt="historic fort palace"),
        stop("City Walk", "activity", 450, "afternoon", excerpt="old city walk"),
    ])
    candidates = [
        candidate(1, "History Museum", "sight", description="historic fort palace", excerpt="historic fort palace"),
        candidate(2, "Spice Cafe", "food", description="cafe food", excerpt="cafe food", section="Eat"),
    ]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info["added"] == 1
    added = filled["days"][0]["stops"][-1]
    assert added["name"] == "Spice Cafe"
    assert added["kind"] == "food"
    assert added["time_slot"] == "evening"


def test_best_remaining_candidate_uses_interest_rank_then_guide_order():
    req = request(interests=["history"])
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    candidates = [
        candidate(1, "Generic Garden", "sight", description="garden", excerpt="garden"),
        candidate(2, "Amber Fort", "sight", description="historic fort", excerpt="historic fort"),
    ]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info["added"] == 1
    assert filled["days"][0]["stops"][-1]["name"] == "Amber Fort"

    tied, tied_info = fill_short_days(
        state(req, [candidate(1, "Place A"), candidate(2, "Place B")]),
        draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")]),
    )
    assert tied_info["added"] == 1
    assert tied["days"][0]["stops"][-1]["name"] == "Place A"


def test_fill_never_adds_avoided_place():
    req = request(avoid=["Forbidden Fort"])
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    filled, info = fill_short_days(state(req, [candidate(1, "Forbidden Fort")]), plan)
    assert info == {"added": 0, "still_short": True}
    assert filled == plan


def test_fill_honours_vegetarian_diet():
    req = request(interests=["food"], diet="vegetarian")
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    candidates = [
        candidate(1, "Meat Dhaba", "food", description="chicken curry", excerpt="chicken curry", section="Eat"),
        candidate(2, "Leaf Cafe", "food", description="vegetable thali", excerpt="vegetable thali", section="Eat"),
    ]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info["added"] == 1
    added = filled["days"][0]["stops"][-1]
    assert added["name"] == "Leaf Cafe"
    assert "Meat Dhaba" not in str(filled)


def test_fill_honours_children_cap_and_nightlife_rule():
    req = request(style="packed", with_children=True, interests=["family"])
    assert target_stops_per_day(req) == 3
    three_stops = draft([
        stop("One", "sight", 400, "morning"),
        stop("Two", "activity", 450, "afternoon"),
        stop("Three", "sight", 400, "evening"),
    ])
    assert not days_below_target(three_stops, req)

    plan = draft([stop("One", "sight", 400, "morning"), stop("Two", "activity", 450, "afternoon")])
    candidates = [
        candidate(1, "Night Club", "activity", description="nightclub party", excerpt="nightclub party"),
        candidate(2, "City Park", "sight", description="family park zoo", excerpt="family park zoo"),
    ]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info["added"] == 1
    added = filled["days"][0]["stops"][-1]
    assert added["name"] == "City Park"
    assert "Night Club" not in str(filled)


def test_fill_skips_candidate_that_would_exceed_budget():
    req = request(budget=1200)
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    filled, info = fill_short_days(state(req, [candidate(1, "Expensive Palace", "sight")]), plan)
    assert info == {"added": 0, "still_short": True}
    assert filled == plan


def test_fill_never_repeats_stop_or_excerpt():
    req = request()
    plan = draft([
        stop("Used Place", "sight", 400, "morning", candidate_id=7, excerpt="shared excerpt"),
        stop("Other Place", "activity", 450, "afternoon", excerpt="other excerpt"),
    ])
    candidates = [
        candidate(7, "Used Place", "sight", excerpt="shared excerpt"),
        candidate(8, "Different Name", "sight", excerpt="shared excerpt"),
        candidate(9, "Fresh Place", "sight", excerpt="fresh excerpt"),
    ]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info["added"] == 1
    names = [item["name"] for item in filled["days"][0]["stops"]]
    assert names[-1] == "Fresh Place"
    assert "Used Place" not in names[1:]
    assert "Different Name" not in names


def test_fill_keeps_original_when_a_passing_check_regresses():
    req = request()
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    checks = [{"name": name, "passed": True, "reason": "ok"} for name in (
        "budget", "logistics", "sources", "avoid", "preferences", "grounding"
    )]
    regressed = [dict(item) for item in checks]
    regressed[0] = {"name": "budget", "passed": False, "reason": "over budget"}
    calls = []

    def fake_run_checks(check_state):
        calls.append(check_state["draft"])
        return checks if len(calls) == 1 else regressed

    with patch.object(day_fill, "run_checks", side_effect=fake_run_checks):
        filled, info = fill_short_days(state(req, [candidate(1, "Fresh Place")]), plan)
    assert info == {"added": 0, "still_short": True}
    assert filled == plan
    assert len(calls) == 2


def test_plan_stays_unchanged_when_nothing_fits():
    req = request(avoid=["Every Place"])
    plan = draft([stop("First", "sight", 400, "morning"), stop("Second", "activity", 450, "afternoon")])
    candidates = [candidate(1, "Every Place"), candidate(2, "Every Place Annex")]
    filled, info = fill_short_days(state(req, candidates), plan)
    assert info == {"added": 0, "still_short": True}
    assert filled == plan
