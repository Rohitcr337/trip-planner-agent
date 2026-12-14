"""Read-only plan snapshot shared by the review agents."""
from __future__ import annotations

import json
from typing import Any

from backend.app.checks import trip_cost_breakdown
from backend.app.costs import estimate_stop_cost
from backend.app.itinerary import kind_from_name
from backend.app.tools import get_distance


def _candidate_kind(candidate: dict[str, Any]) -> str | None:
    return candidate.get("kind") or kind_from_name(
        f"{candidate.get('name', '')} {candidate.get('description', '')} {candidate.get('excerpt', '')}"
    )


def _candidate_cost(candidate: dict[str, Any], costs: dict[str, Any]) -> float:
    return float(estimate_stop_cost(_candidate_kind(candidate), costs) or 0)


def _stop_label(day_index: int, stop_index: int) -> str:
    return f"D{day_index}S{stop_index + 1}"


def _leg_minutes(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any] | None:
    a_lat, a_lon = a.get("lat"), a.get("lon")
    b_lat, b_lon = b.get("lat"), b.get("lon")
    if None in (a_lat, a_lon, b_lat, b_lon):
        return None
    try:
        result = get_distance(
            {"lat": a_lat, "lon": a_lon},
            {"lat": b_lat, "lon": b_lon},
        )
    except Exception:
        return None
    return {"km": result.get("km"), "minutes": result.get("minutes"), "source": result.get("source")}


def build_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    """Build the stable, read-only view every review agent receives."""
    request = state.get("request") or {}
    draft = state.get("draft") or {}
    live_data = state.get("live_data") or {}
    costs = live_data.get("costs") or {}
    weather = live_data.get("weather") or {}
    forecast = {str(item.get("date")): item for item in weather.get("days") or [] if item.get("date")}

    stops: list[dict[str, Any]] = []
    labels: dict[str, tuple[int, int]] = {}
    days: list[dict[str, Any]] = []
    for day_index, day in enumerate(draft.get("days") or [], start=1):
        day_date = day.get("date")
        day_weather = forecast.get(str(day_date)) if day_date else None
        day_stops: list[dict[str, Any]] = []
        legs: list[dict[str, Any]] = []
        previous = None
        for stop_index, stop in enumerate(day.get("stops") or []):
            label = _stop_label(day_index, stop_index)
            labels[label] = (day_index - 1, stop_index)
            leg = None
            if previous is not None:
                leg = _leg_minutes(previous, stop)
                if leg is not None:
                    legs.append({"from": previous.get("_label"), "to": label, **leg})
            item = {
                "label": label,
                "day": day_index,
                "name": stop.get("name"),
                "area": stop.get("area"),
                "kind": stop.get("kind"),
                "time_slot": stop.get("time_slot"),
                "duration_minutes": stop.get("duration_minutes"),
                "est_cost_inr": stop.get("est_cost_inr"),
                "outdoor": stop.get("outdoor"),
                "unverified": stop.get("unverified"),
                "candidate_id": stop.get("candidate_id"),
                "lat": stop.get("lat"),
                "lon": stop.get("lon"),
                "notes": stop.get("notes"),
                "excerpt": stop.get("excerpt"),
                "reasons": stop.get("reasons") or [],
                "leg_from_previous": leg,
            }
            day_stops.append(item)
            previous = {**stop, "_label": label}
        travel_minutes = sum(float(leg.get("minutes") or 0) for leg in legs)
        active_minutes = sum(int(stop.get("duration_minutes") or 0) for stop in day_stops)
        days.append({
            "day": day_index,
            "date": day_date,
            "stops": day_stops,
            "legs": legs,
            "travel_minutes": travel_minutes if legs else None,
            "active_minutes": active_minutes,
            "weather": day_weather,
            "outdoor_count": sum(1 for stop in day_stops if stop.get("outdoor")),
        })
        stops.extend(day_stops)

    candidates = []
    for candidate in state.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        kind = _candidate_kind(candidate)
        candidates.append({
            "id": candidate.get("id"),
            "name": candidate.get("name"),
            "kind": kind,
            "area": candidate.get("area"),
            "description": candidate.get("description"),
            "excerpt": candidate.get("excerpt"),
            "est_cost_inr": _candidate_cost(candidate, costs),
            "source": candidate.get("source"),
        })

    breakdown = trip_cost_breakdown(draft, request, costs)
    estimate = float(
        breakdown.get("estimate_inr")
        if breakdown.get("estimate_inr") is not None
        else draft.get("total_est_cost_inr") or 0
    )
    budget = float(request.get("budget") or 0)
    return {
        "request": {
            "destination": request.get("destination"),
            "days": request.get("days"),
            "budget": request.get("budget"),
            "interests": request.get("interests") or [],
            "style": request.get("style"),
            "start_date": request.get("start_date"),
            "avoid": request.get("avoid") or [],
            "with_children": bool(request.get("with_children")),
            "diet": request.get("diet") or "any",
        },
        "costs": costs,
        "estimate": estimate,
        "budget": budget,
        "budget_headroom": budget - estimate,
        "breakdown": breakdown,
        "days": days,
        "stops": stops,
        "stop_labels": labels,
        "candidates": candidates,
        "checks": state.get("checks") or [],
        "weather_available": bool(weather.get("available")),
    }


def snapshot_json(snapshot: dict[str, Any], *, compact: bool = False) -> str:
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)
