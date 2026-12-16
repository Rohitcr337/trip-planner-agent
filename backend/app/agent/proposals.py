"""Typed review proposals, code-computed effects and plan simulation."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from pydantic import BaseModel, Field

from backend.app.checks import check_avoid, check_preferences, run_checks
from backend.app.costs import stop_cost
from backend.app.candidate_rules import stop_reasons
from backend.app.itinerary import Itinerary, Source, kind_from_name

DURATION_MINUTES_BY_KIND = {"sight": 90, "activity": 90, "food": 60, None: 90}
TIME_SLOTS = ("morning", "afternoon", "evening", "evening")


class Proposal(BaseModel):
    id: str
    agent: str
    type: str
    day: int | None = None
    stop: str | None = None
    candidate_id: int | None = None
    new_order: list[str] | None = None
    target_day: int | None = None
    reason: str = Field(default="", max_length=100)
    effect: dict[str, Any] = Field(default_factory=dict)


def _kind(candidate_or_stop: dict[str, Any]) -> str | None:
    return candidate_or_stop.get("kind") or kind_from_name(
        f"{candidate_or_stop.get('name', '')} {candidate_or_stop.get('description', '')} {candidate_or_stop.get('excerpt', '')}"
    )


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _stop_key(stop: dict[str, Any]) -> str:
    return _norm(stop.get("name")) or _norm(stop.get("excerpt"))


def candidate_to_stop(candidate: dict[str, Any], costs: dict[str, Any], position: int, *, notes: str = "") -> dict[str, Any] | None:
    kind = _kind(candidate)
    if kind not in DURATION_MINUTES_BY_KIND:
        return None
    source = candidate.get("source") or {}
    cost, cost_source = stop_cost(candidate, costs)
    return {
        "name": candidate.get("name"),
        "candidate_id": candidate.get("id"),
        "area": candidate.get("area") or "",
        "kind": kind,
        "outdoor": None,
        "passage_ids": [],
        "notes": notes or str(candidate.get("description") or "")[:160],
        "time_slot": TIME_SLOTS[min(position, len(TIME_SLOTS) - 1)],
        "duration_minutes": DURATION_MINUTES_BY_KIND[kind],
        "est_cost_inr": float(cost or 0),
        "cost_source": cost_source,
        "sources": [Source.model_validate(source).model_dump()] if source.get("source_name") else [],
        "unverified": False,
        "excerpt": str(candidate.get("excerpt") or candidate.get("description") or "")[:200],
        "lat": None,
        "lon": None,
        "reasons": [],
    }


def _find_stop(draft: dict[str, Any], snapshot: dict[str, Any], label: str) -> tuple[int, int] | None:
    loc = (snapshot.get("stop_labels") or {}).get(label)
    if loc is None:
        return None
    day_index, stop_index = loc
    days = draft.get("days") or []
    if 0 <= day_index < len(days) and 0 <= stop_index < len(days[day_index].get("stops") or []):
        return day_index, stop_index
    return None


def _day_travel_minutes(stops: list[dict[str, Any]]) -> float | None:
    total = 0.0
    measured = False
    for previous, current in zip(stops, stops[1:]):
        a_lat, a_lon = previous.get("lat"), previous.get("lon")
        b_lat, b_lon = current.get("lat"), current.get("lon")
        if None in (a_lat, a_lon, b_lat, b_lon):
            continue
        try:
            from backend.app.tools import get_distance
            leg = get_distance({"lat": a_lat, "lon": a_lon}, {"lat": b_lat, "lon": b_lon})
            total += float(leg.get("minutes") or 0)
            measured = True
        except Exception:
            continue
    return total if measured else None


def _metrics(draft: dict[str, Any]) -> dict[str, Any]:
    cost = sum(float(stop.get("est_cost_inr") or 0) for day in draft.get("days") or [] for stop in day.get("stops") or [])
    travel = 0.0
    measured = False
    for day in draft.get("days") or []:
        value = _day_travel_minutes(day.get("stops") or [])
        if value is not None:
            travel += value
            measured = True
    return {"cost": cost, "travel_minutes": travel if measured else None}


def simulate(draft: dict[str, Any], proposal: Proposal | dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return a new draft with the proposal applied, or raise ValueError."""
    data = proposal.model_dump() if isinstance(proposal, Proposal) else dict(proposal)
    ptype = data.get("type")
    edited = copy.deepcopy(draft)
    days = edited.get("days") or []
    costs = snapshot.get("costs") or {}
    request = snapshot.get("request") or {}

    if ptype in {"swap", "drop"}:
        loc = _find_stop(edited, snapshot, str(data.get("stop") or ""))
        if loc is None:
            raise ValueError("unknown stop")
        day_index, stop_index = loc
        day = days[day_index]
        stops = day.get("stops") or []
        old_stop = stops[stop_index]
        if ptype == "drop":
            stops.pop(stop_index)
        else:
            candidate_id = data.get("candidate_id")
            candidate = next((item for item in snapshot.get("candidates") or [] if item.get("id") == candidate_id), None)
            if candidate is None:
                raise ValueError("unknown candidate")
            old_kind = _kind(old_stop)
            new_kind = _kind(candidate)
            if old_kind and new_kind and old_kind != new_kind:
                swappable = {old_kind, new_kind} <= {"sight", "activity"}
                if not swappable:
                    raise ValueError("wrong kind for a swap")
            replacement = candidate_to_stop(candidate, costs, stop_index, notes=old_stop.get("notes") or "")
            if replacement is None:
                raise ValueError("candidate cannot be used")
            replacement["time_slot"] = old_stop.get("time_slot") or replacement["time_slot"]
            replacement["lat"], replacement["lon"] = old_stop.get("lat"), old_stop.get("lon")
            replacement["reasons"] = stop_reasons(request, replacement)
            stops[stop_index] = replacement
        day["stops"] = stops
    elif ptype == "reorder":
        day_index = int(data.get("day") or 0) - 1
        if not 0 <= day_index < len(days):
            raise ValueError("unknown day")
        order = data.get("new_order") or []
        day = days[day_index]
        stops = day.get("stops") or []
        by_label = {f"D{day_index + 1}S{i + 1}": stop for i, stop in enumerate(stops)}
        if sorted(order) != sorted(by_label) or len(order) != len(stops):
            raise ValueError("new_order must list every stop on the day")
        day["stops"] = [by_label[label] for label in order]
    elif ptype == "move":
        loc = _find_stop(edited, snapshot, str(data.get("stop") or ""))
        target_day = int(data.get("target_day") or 0) - 1
        if loc is None or not 0 <= target_day < len(days):
            raise ValueError("unknown stop or target day")
        day_index, stop_index = loc
        if day_index == target_day:
            raise ValueError("move needs a different day")
        stop = days[day_index]["stops"].pop(stop_index)
        stop["time_slot"] = TIME_SLOTS[min(len(days[target_day]["stops"]), len(TIME_SLOTS) - 1)]
        days[target_day]["stops"].append(stop)
    else:
        raise ValueError("unknown proposal type")

    edited["total_est_cost_inr"] = sum(
        float(stop.get("est_cost_inr") or 0) for day in edited.get("days") or [] for stop in day.get("stops") or []
    )
    try:
        return Itinerary.model_validate(edited).model_dump(mode="json")
    except Exception as exc:
        raise ValueError("edited plan was not a valid itinerary") from exc


def validate_proposal(proposal: Proposal | dict[str, Any], snapshot: dict[str, Any], draft: dict[str, Any]) -> str | None:
    """Return a rejection reason, or None when the proposal is structurally safe."""
    data = proposal.model_dump() if isinstance(proposal, Proposal) else dict(proposal)
    try:
        edited = simulate(draft, data, snapshot)
    except ValueError as exc:
        return str(exc)
    request = snapshot.get("request") or {}
    avoid = check_avoid(edited, request)
    if not avoid.passed:
        return avoid.reason or "avoided place"
    preferences = check_preferences(edited, request)
    if not preferences.passed:
        return preferences.reason or "preference violation"
    names = [_stop_key(stop) for day in edited.get("days") or [] for stop in day.get("stops") or []]
    if len(names) != len(set(names)):
        return "duplicate stops"
    return None


def compute_effect(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    old = _metrics(before)
    new = _metrics(after)
    delta_cost = round(new["cost"] - old["cost"], 2)
    old_travel = old["travel_minutes"]
    new_travel = new["travel_minutes"]
    delta_travel = (
        round(new_travel - old_travel, 1)
        if old_travel is not None and new_travel is not None else None
    )
    return {"delta_cost_inr": delta_cost, "delta_travel_minutes": delta_travel}


def with_effect(proposal: Proposal | dict[str, Any], snapshot: dict[str, Any], draft: dict[str, Any]) -> Proposal:
    data = proposal.model_dump() if isinstance(proposal, Proposal) else dict(proposal)
    try:
        after = simulate(draft, data, snapshot)
        effect = compute_effect(draft, after)
    except Exception:
        effect = {"delta_cost_inr": None, "delta_travel_minutes": None, "error": "could not simulate"}
    existing = data.get("effect") or {}
    data["effect"] = {**existing, **effect}
    return Proposal.model_validate(data)


def proposal_touches(proposal: Proposal | dict[str, Any]) -> set[str]:
    data = proposal.model_dump() if isinstance(proposal, Proposal) else dict(proposal)
    touches = set()
    if data.get("stop"):
        touches.add(str(data["stop"]))
    if data.get("day"):
        touches.add(f"day:{int(data['day'])}")
    if data.get("target_day"):
        touches.add(f"day:{int(data['target_day'])}")
    if data.get("new_order"):
        touches.add(f"day:{int(data.get('day') or 0)}")
    return touches


def detect_conflicts(proposals: list[Proposal | dict[str, Any]]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    items = [p.model_dump() if isinstance(p, Proposal) else dict(p) for p in proposals]
    for i, first in enumerate(items):
        for second in items[i + 1:]:
            shared = proposal_touches(first) & proposal_touches(second)
            if shared:
                conflicts.append({
                    "proposals": [first.get("id"), second.get("id")],
                    "reason": "the proposals touch the same stop or day",
                    "shared": sorted(shared),
                })
                continue
            first_effect = first.get("effect") or {}
            second_effect = second.get("effect") or {}
            first_cost = first_effect.get("delta_cost_inr")
            second_cost = second_effect.get("delta_cost_inr")
            first_travel = first_effect.get("delta_travel_minutes")
            second_travel = second_effect.get("delta_travel_minutes")
            if (
                isinstance(first_travel, (int, float)) and first_travel > 0
                and isinstance(second_cost, (int, float)) and second_cost < 0
            ) or (
                isinstance(second_travel, (int, float)) and second_travel > 0
                and isinstance(first_cost, (int, float)) and first_cost < 0
            ):
                conflicts.append({
                    "proposals": [first.get("id"), second.get("id")],
                    "reason": "one proposal raises travel while another cuts cost",
                    "shared": [],
                })
    return conflicts
