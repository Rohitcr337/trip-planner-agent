"""Deterministically fill short days from unused guide candidates."""
from __future__ import annotations

import copy
import re
from typing import Any

from pydantic import ValidationError

from backend.app.checks import BUDGET_TOLERANCE, run_checks, trip_cost_breakdown
from backend.app.costs import stop_cost
from backend.app.candidate_rules import (
    MEAT_WORDS,
    NIGHTLIFE_WORDS,
    canonical_interests,
    contains_any_word,
    interest_score,
    stop_reasons,
)
from backend.app.itinerary import Itinerary, Source, kind_from_name

TARGET_STOPS_PER_DAY = {"relaxed": 3, "packed": 4}
MAX_STOPS_WITH_CHILDREN = 3
TIME_SLOTS = ("morning", "afternoon", "evening", "evening")
DURATION_MINUTES_BY_KIND = {"sight": 90, "activity": 90, "food": 60, None: 90}
MAX_EXCERPT_CHARS = 200
FOOD_INTEREST_WORDS = {
    "food", "eat", "eating", "restaurant", "restaurants", "cuisine", "dining",
    "meal", "meals",
}


def target_stops_per_day(request: dict[str, Any]) -> int:
    if request.get("with_children"):
        return MAX_STOPS_WITH_CHILDREN
    return TARGET_STOPS_PER_DAY.get(str(request.get("style") or "relaxed"), 3)


def days_below_target(draft: dict[str, Any] | None, request: dict[str, Any]) -> bool:
    target = target_stops_per_day(request)
    return any(
        len(day.get("stops") or []) < target
        for day in (draft or {}).get("days") or []
    )


def _normalise(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _excerpt_key(value: Any) -> str:
    return _normalise(str(value or "")[:MAX_EXCERPT_CHARS])


def _candidate_kind(candidate: dict[str, Any]) -> str | None:
    return candidate.get("kind") or kind_from_name(
        f"{candidate.get('name', '')} {candidate.get('description', '')} {candidate.get('excerpt', '')}"
    )


def _candidate_text(candidate: dict[str, Any], kind: str | None) -> str:
    return " ".join(
        str(candidate.get(field) or "")
        for field in ("name", "kind", "description", "excerpt", "area")
    ) + f" {kind or ''}"


def _has_source(candidate: dict[str, Any]) -> bool:
    source = candidate.get("source")
    return (
        isinstance(source, dict)
        and bool(source.get("source_name"))
        and bool(source.get("source_url"))
        and isinstance(source.get("section"), str)
    )


def _avoid_match(name: str, avoid: list[Any]) -> bool:
    normal_name = _normalise(name)
    if not normal_name:
        return False
    for entry in avoid:
        normal_entry = _normalise(entry)
        if normal_entry and (
            normal_entry == normal_name
            or normal_entry in normal_name
            or normal_name in normal_entry
        ):
            return True
    return False


def _food_interest(request: dict[str, Any]) -> bool:
    interests = request.get("interests") or []
    if "food" in canonical_interests(interests):
        return True
    return any(
        word in FOOD_INTEREST_WORDS
        for interest in interests
        for word in re.findall(r"[a-z0-9]+", str(interest).casefold())
    )


def _eligible(
    candidate: dict[str, Any],
    *,
    request: dict[str, Any],
    used_ids: set[int],
    used_names: set[str],
    used_excerpts: set[str],
) -> bool:
    candidate_id = candidate.get("id")
    if type(candidate_id) is int and candidate_id in used_ids:
        return False
    name = str(candidate.get("name") or "").strip()
    name_key = _normalise(name)
    if not name or name_key in used_names:
        return False
    excerpt_key = _excerpt_key(candidate.get("excerpt") or candidate.get("description"))
    if excerpt_key and excerpt_key in used_excerpts:
        return False
    if _avoid_match(name, request.get("avoid") or []):
        return False
    kind = candidate.get("_kind")
    text = _candidate_text(candidate, kind)
    if request.get("diet") == "vegetarian" and kind == "food" and contains_any_word(text, MEAT_WORDS):
        return False
    if request.get("with_children") and contains_any_word(text, NIGHTLIFE_WORDS):
        return False
    return True


def _stop_from_candidate(
    candidate: dict[str, Any],
    request: dict[str, Any],
    costs: dict[str, Any],
    position: int,
) -> dict[str, Any] | None:
    kind = candidate.get("_kind")
    if kind not in DURATION_MINUTES_BY_KIND:
        return None
    passage_id = candidate.get("passage_id")
    cost, cost_source = stop_cost(candidate, costs)
    stop = {
        "name": str(candidate.get("name") or "").strip(),
        "candidate_id": candidate.get("id"),
        "area": str(candidate.get("area") or request.get("destination") or ""),
        "kind": kind,
        "outdoor": None,
        "passage_ids": [int(passage_id)] if type(passage_id) is int else [],
        "notes": "",
        "time_slot": TIME_SLOTS[min(position, len(TIME_SLOTS) - 1)],
        "duration_minutes": DURATION_MINUTES_BY_KIND[kind],
        "est_cost_inr": cost,
        "cost_source": cost_source,
        "sources": [Source.model_validate(candidate["source"]).model_dump()],
        "unverified": False,
        "excerpt": str(candidate.get("excerpt") or candidate.get("description") or "")[:MAX_EXCERPT_CHARS],
        "lat": None,
        "lon": None,
    }
    stop["reasons"] = stop_reasons(request, stop)
    return stop


def _mark_used(stop: dict[str, Any], used_ids: set[int], used_names: set[str], used_excerpts: set[str]) -> None:
    candidate_id = stop.get("candidate_id")
    if type(candidate_id) is int:
        used_ids.add(candidate_id)
    name_key = _normalise(stop.get("name"))
    if name_key:
        used_names.add(name_key)
    excerpt_key = _excerpt_key(stop.get("excerpt"))
    if excerpt_key:
        used_excerpts.add(excerpt_key)


def _regressed(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> bool:
    after_by_name = {item.get("name"): item for item in after if isinstance(item, dict)}
    return any(
        item.get("passed") and not after_by_name.get(item.get("name"), {}).get("passed")
        for item in before
        if isinstance(item, dict)
    )


def fill_short_days(state: dict[str, Any], draft: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Add unused guide candidates to days below the pace target when checks stay safe."""
    request = state.get("request") or {}
    if not isinstance(draft, dict) or not draft.get("days"):
        return draft, {"added": 0, "still_short": days_below_target(draft, request)}
    if not days_below_target(draft, request):
        return draft, {"added": 0, "still_short": False}

    candidates = [
        dict(candidate) for candidate in (state.get("candidates") or [])
        if isinstance(candidate, dict) and str(candidate.get("name") or "").strip() and _has_source(candidate)
    ]
    if not candidates:
        return draft, {"added": 0, "still_short": True}

    costs = (state.get("live_data") or {}).get("costs") or {}
    interests = request.get("interests") or []
    ranked: list[dict[str, Any]] = []
    for index, candidate in enumerate(candidates):
        kind = _candidate_kind(candidate)
        if kind not in DURATION_MINUTES_BY_KIND:
            continue
        candidate["_kind"] = kind
        candidate["_index"] = index
        candidate["_score"] = interest_score(interests, _candidate_text(candidate, kind), kind)
        candidate["_cost"], candidate["_cost_source"] = stop_cost(candidate, costs)
        ranked.append(candidate)
    ranked.sort(key=lambda candidate: (-candidate["_score"], candidate["_index"]))
    if not ranked:
        return draft, {"added": 0, "still_short": True}

    filled = copy.deepcopy(draft)
    used_ids: set[int] = set()
    used_names: set[str] = set()
    used_excerpts: set[str] = set()
    for day in filled.get("days") or []:
        for stop in day.get("stops") or []:
            _mark_used(stop, used_ids, used_names, used_excerpts)

    breakdown = trip_cost_breakdown(filled, request, costs)
    fixed_total = None
    if breakdown.get("estimate_inr") is not None and breakdown.get("stops_inr") is not None:
        fixed_total = float(breakdown["estimate_inr"]) - float(breakdown["stops_inr"])
    stop_total = float(breakdown.get("stops_inr") or 0)
    budget = float(request["budget"]) if request.get("budget") is not None else None
    check_budget_limit = fixed_total is not None and budget is not None
    target = target_stops_per_day(request)
    food_interest = _food_interest(request)
    added = 0

    def budget_fits(candidate: dict[str, Any]) -> bool:
        if not check_budget_limit:
            return True
        return stop_total + float(candidate.get("_cost") or 0) + fixed_total <= budget + BUDGET_TOLERANCE

    for day in filled.get("days") or []:
        stops = day.setdefault("stops", [])
        while len(stops) < target:
            position = len(stops)
            slot = TIME_SLOTS[min(position, len(TIME_SLOTS) - 1)]
            eligible = [
                candidate for candidate in ranked
                if _eligible(
                    candidate,
                    request=request,
                    used_ids=used_ids,
                    used_names=used_names,
                    used_excerpts=used_excerpts,
                ) and budget_fits(candidate)
            ]
            if not eligible:
                break
            if slot == "evening" and food_interest:
                food = [candidate for candidate in eligible if candidate.get("_kind") == "food"]
                chosen = (food or eligible)[0]
            else:
                chosen = eligible[0]
            stop = _stop_from_candidate(chosen, request, costs, position)
            if stop is None:
                _mark_used({"candidate_id": chosen.get("id"), "name": chosen.get("name"), "excerpt": chosen.get("excerpt")}, used_ids, used_names, used_excerpts)
                continue
            stops.append(stop)
            stop_total += float(stop.get("est_cost_inr") or 0)
            _mark_used(stop, used_ids, used_names, used_excerpts)
            added += 1

    if not added:
        return draft, {"added": 0, "still_short": days_below_target(draft, request)}

    filled["total_est_cost_inr"] = sum(
        float(stop.get("est_cost_inr") or 0)
        for day in filled.get("days") or []
        for stop in day.get("stops") or []
    )
    try:
        validated = Itinerary.model_validate(filled).model_dump(mode="json")
    except ValidationError:
        return draft, {"added": 0, "still_short": days_below_target(draft, request)}

    check_state = {
        "draft": validated,
        "request": request,
        "live_data": state.get("live_data") or {},
        "passages": state.get("passages") or [],
    }
    before_checks = run_checks({**check_state, "draft": draft})
    after_checks = run_checks(check_state)
    if _regressed(before_checks, after_checks):
        return draft, {"added": 0, "still_short": days_below_target(draft, request)}
    return validated, {"added": added, "still_short": days_below_target(validated, request)}
