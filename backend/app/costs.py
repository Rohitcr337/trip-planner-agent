"""
costs.py — load the hand-maintained per-city cost estimates.

data/costs.json holds estimated costs in INR. Values are filled in by hand;
null means "not filled in yet". load_costs(city) returns the city's values
plus a "complete" flag, and raises a clear error for an unknown city.
"""
from __future__ import annotations

import json
import re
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


FREE_WORDS = {
    "beach", "market", "bazaar", "street", "promenade", "viewpoint",
    "square", "waterfront", "riverside", "church", "temple",
}
LOW_WORDS = {"museum", "garden", "gallery"}
MID_WORDS = {"fort", "palace", "observatory", "zoo", "sanctuary", "national park"}
HIGH_WORDS = {"kitesurf", "paraglid", "jet ski", "parasail", "bungee", "scuba", "safari", "cruise"}

_AMOUNT_RE = re.compile(
    r"(?:INR|Rs\.?|₹)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:rupees|rs\.?|inr)\b",
    re.IGNORECASE,
)


def _normalise_words(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _has_any_word(text: str, words: set[str]) -> bool:
    normalised = f" {_normalise_words(text)} "
    return any(f" {_normalise_words(word)} " in normalised for word in words)


def _tier_from_text(text: Any) -> str | None:
    if not text:
        return None
    value = str(text)
    for words, tier in (
        (FREE_WORDS, "free"),
        (LOW_WORDS, "low"),
        (MID_WORDS, "mid"),
        (HIGH_WORDS, "high"),
    ):
        if _has_any_word(value, words):
            return tier
    return None


def _guide_amount(text: Any) -> float | None:
    amounts: list[float] = []
    for match in _AMOUNT_RE.finditer(str(text or "")):
        raw = match.group(1) or match.group(2)
        try:
            amount = float(str(raw).replace(",", ""))
        except (TypeError, ValueError):
            continue
        if 10 <= amount <= 20000:
            amounts.append(amount)
    return min(amounts) if amounts else None


def _tier_cost(tier: str, costs: dict[str, Any]) -> float | None:
    if tier == "free":
        return 0.0
    low = costs.get("typical_entry_fee_low")
    high = costs.get("typical_entry_fee_high")
    if tier == "low":
        value = low
    elif tier == "mid":
        value = (float(low) + float(high)) / 2 if low is not None and high is not None else low
    else:
        value = high if high is not None else low
    return float(value) if value is not None else None


def stop_cost(candidate: dict[str, Any], costs: dict[str, Any]) -> tuple[float, str]:
    """Return (estimated INR, cost_source) for a guide candidate or stop."""
    kind = candidate.get("kind") or candidate.get("_kind")
    if kind == "food":
        return estimate_stop_cost(kind, costs), "default"
    description = " ".join(
        str(candidate.get(field) or "")
        for field in ("description", "excerpt")
    )
    amount = _guide_amount(description)
    if amount is not None:
        return amount, "guide"
    tier = _tier_from_text(candidate.get("name")) or _tier_from_text(description)
    if tier is not None:
        value = _tier_cost(tier, costs)
        if value is not None:
            return value, "tier"
    return estimate_stop_cost(kind, costs), "default"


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
