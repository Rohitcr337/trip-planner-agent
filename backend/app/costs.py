"""
costs.py — load the hand-maintained per-city cost estimates.

data/costs.json holds estimated costs in INR. Values are filled in by hand;
null means "not filled in yet". load_costs(city) returns the city's values
plus a "complete" flag, and raises a clear error for an unknown city.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
COSTS_PATH = ROOT / "data" / "costs.json"
MEALS_PER_DAY = 2

REQUIRED_FIELDS = (
    "meal_budget",
    "meal_mid",
    "local_transport_per_day",
    "typical_entry_fee_low",
    "typical_entry_fee_high",
    "stay_budget_per_night",
    "stay_mid_per_night",
)


def estimate_stop_cost(kind: str | None, costs: dict[str, Any]) -> float:
    """Return one stop's table-based estimate using the sample-plan rules."""
    if kind == "food":
        value = costs.get("meal_budget")
    elif kind == "activity":
        low = costs.get("typical_entry_fee_low")
        high = costs.get("typical_entry_fee_high")
        value = (float(low) + float(high)) / 2 if low is not None and high is not None else low
    else:
        value = costs.get("typical_entry_fee_low")
    return float(value) if value is not None else 0.0


def minimum_fixed_cost(costs: dict[str, Any], days: int) -> float | None:
    """Return transport, meals and stay cost, or None when the table is incomplete."""
    if not isinstance(costs, dict) or costs.get("complete") is not True:
        return None
    try:
        transport = float(costs["local_transport_per_day"])
        meal = float(costs["meal_budget"])
        stay = float(costs["stay_budget_per_night"])
        day_count = int(days)
    except (KeyError, TypeError, ValueError):
        return None
    if day_count < 1:
        return None
    return day_count * (transport + MEALS_PER_DAY * meal) + max(day_count - 1, 0) * stay


def _load_file() -> dict[str, Any]:
    try:
        return json.loads(COSTS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Costs file not found at {COSTS_PATH}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read costs file at {COSTS_PATH}: {exc}") from exc


def load_costs(city: str) -> dict[str, Any]:
    """
    Return the estimated costs for one city plus "complete": bool.

    Raises ValueError for an unknown city or a city entry with missing fields.
    """
    data = _load_file()
    values = data.get(city)
    if not isinstance(values, dict):
        known = ", ".join(sorted(key for key in data if key != "note"))
        raise ValueError(f"Unknown city for costs: {city!r}. Known cities: {known}.")

    missing = [field for field in REQUIRED_FIELDS if field not in values]
    if missing:
        raise ValueError(f"Costs for {city!r} are missing fields: {', '.join(missing)}.")

    result = {field: values[field] for field in REQUIRED_FIELDS}
    result["complete"] = all(value is not None for value in result.values())
    return result
