from backend.app.checks import check_budget, trip_cost_breakdown
from backend.app.costs import stop_cost

COSTS = {
    "meal_budget": 300,
    "typical_entry_fee_low": 100,
    "typical_entry_fee_high": 400,
    "local_transport_per_day": 50,
    "stay_budget_per_night": 500,
    "complete": True,
}


def candidate(name, kind="sight", description="", excerpt=""):
    return {"name": name, "kind": kind, "description": description, "excerpt": excerpt}


def test_price_tiers_use_cost_table():
    assert stop_cost(candidate("Calangute Beach"), COSTS) == (0.0, "tier")
    assert stop_cost(candidate("City Museum"), COSTS) == (100.0, "tier")
    assert stop_cost(candidate("Amber Fort"), COSTS) == (250.0, "tier")
    assert stop_cost(candidate("Scuba diving"), COSTS) == (400.0, "tier")


def test_guide_amount_wins_and_ignores_implausible_values():
    assert stop_cost(candidate("Old Gate", description="Entry is INR 1,250 per person."), COSTS) == (1250.0, "guide")
    assert stop_cost(candidate("Old Gate", description="Entry is ₹5 or INR 900."), COSTS) == (900.0, "guide")
    assert stop_cost(candidate("Old Gate", description="Entry is ₹5."), COSTS)[1] != "guide"


def test_name_words_are_checked_before_description():
    assert stop_cost(candidate("Beach Museum", description="high-end scuba school"), COSTS)[0] == 0.0
    assert stop_cost(candidate("Workshop", description="museum entry"), COSTS) == (100.0, "tier")


def test_food_keeps_meal_budget():
    assert stop_cost(candidate("Beach Cafe", kind="food", description="INR 999 set meal"), COSTS) == (300.0, "default")


def test_budget_check_uses_the_same_helper_total():
    cost, source = stop_cost(candidate("Amber Fort"), COSTS)
    stop = {
        "name": "Amber Fort",
        "kind": "sight",
        "excerpt": "",
        "est_cost_inr": cost,
        "cost_source": source,
        "duration_minutes": 90,
    }
    draft = {"days": [{"day": 1, "stops": [stop]}]}
    request = {"destination": "Jaipur", "days": 1, "budget": 10000}
    assert trip_cost_breakdown(draft, request, COSTS)["stops_inr"] == cost
    assert check_budget(draft, request, COSTS).passed is True
