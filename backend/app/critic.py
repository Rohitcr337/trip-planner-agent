"""Deterministic and model-based critics for a finished itinerary draft.

A critic looks at a plan whose hard checks already passed and may propose
swaps. It never changes names, costs, times or sources itself: it only names
stop numbers and candidate ids. The editor in graph/nodes.py applies the
swaps and re-runs the hard checks.

The rules critic uses only the interest lexicon and makes no model call.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Iterator

from backend.app.candidate_rules import (
    INTEREST_LEXICON, canonical_interests, interest_score,
)
from backend.app.fake_model import _matches_avoid

DEFAULT_PLANNER_CRITIC = "off"
DEFAULT_MAX_CRITIC_SWAPS = 2
CRITIC_SETTINGS = ("off", "rules", "llm")
ISSUE_TYPES = frozenset({"interest_fit", "variety", "pacing", "geography", "redundant"})
VERDICTS = frozenset({"ok", "revise"})
MAX_ISSUE_NOTE_CHARS = 120
MAX_ISSUES = 20


class CriticResponseError(ValueError):
    """A model reply that cannot be interpreted as the compact critic contract."""


def get_planner_critic() -> str:
    """Return the configured critic setting (off, rules or llm)."""
    raw = (os.getenv("PLANNER_CRITIC") or "").strip().lower()
    value = raw or DEFAULT_PLANNER_CRITIC
    if value not in CRITIC_SETTINGS:
        raise ValueError("PLANNER_CRITIC must be one of: off, rules, llm.")
    return value


def get_max_critic_swaps() -> int:
    """Return the maximum number of swaps a single critic round may propose."""
    raw = os.getenv("MAX_CRITIC_SWAPS")
    if raw is None or not raw.strip():
        return DEFAULT_MAX_CRITIC_SWAPS
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError("MAX_CRITIC_SWAPS must be a positive integer.") from exc
    if value <= 0:
        raise ValueError("MAX_CRITIC_SWAPS must be a positive integer.")
    return value


def resolve_critic_setting(request_flag: bool, *, signed_in: bool, live: bool) -> str:
    """Server-side setting: the env value wins; a request flag only upgrades off to llm."""
    setting = get_planner_critic()
    if setting != "off":
        return setting
    if request_flag and signed_in and live:
        return "llm"
    return "off"


def effective_critic_setting(state: dict[str, Any]) -> str:
    """Return the critic setting for a run, preferring the per-request value."""
    setting = state.get("critic_setting")
    if isinstance(setting, str) and setting:
        return setting
    return get_planner_critic()


# ── Reading a plan ────────────────────────────────────────────────────────────

def iter_stops(draft: dict[str, Any]) -> Iterator[tuple[int, int, int, dict, dict]]:
    """Yield (stop number, day index, stop index, day, stop) numbered across the plan."""
    number = 0
    for day_index, day in enumerate(draft.get("days") or []):
        for stop_index, stop in enumerate(day.get("stops") or []):
            if not isinstance(stop, dict):
                continue
            number += 1
            yield number, day_index, stop_index, day, stop


def stop_numbers(draft: dict[str, Any]) -> set[int]:
    return {number for number, *_ in iter_stops(draft)}


def stop_locations(draft: dict[str, Any]) -> dict[int, tuple[int, int]]:
    return {number: (day_index, stop_index)
            for number, day_index, stop_index, _, _ in iter_stops(draft)}


def _stop_text(stop: dict[str, Any]) -> str:
    return f"{stop.get('name', '')} {stop.get('kind') or ''} {stop.get('excerpt', '')}"


def candidate_is_usable(candidate: dict[str, Any]) -> bool:
    """A candidate can be completed into a stop only when its name and passage exist."""
    return bool(str(candidate.get("name") or "").strip()) and candidate.get("passage_id") is not None


def critic_ready(state: dict[str, Any]) -> tuple[bool, str | None]:
    """Return whether the draft can be critiqued, with a note when it cannot."""
    draft = state.get("draft")
    if not isinstance(draft, dict):
        return False, "there is no draft to critique"
    candidates = [item for item in (state.get("candidates") or []) if isinstance(item, dict)]
    if not candidates:
        return False, "the draft used free-text stops without candidates"
    if not any(stop.get("candidate_id") is not None
               for _, _, _, _, stop in iter_stops(draft)):
        return False, "the draft used free-text stops without candidates"
    return True, None


# ── Prompt ────────────────────────────────────────────────────────────────────

def _weather_summary(state: dict[str, Any]) -> str:
    weather = ((state.get("live_data") or {}).get("weather")) or {}
    if not weather.get("available"):
        return "weather unavailable"
    rainy = [
        str(day.get("date") or index + 1)
        for index, day in enumerate(weather.get("days") or [])
        if day.get("rainy")
    ]
    return "rainy days: " + (", ".join(rainy) if rainy else "none")


def build_critic_prompt(state: dict[str, Any], *, max_swaps: int | None = None) -> str:
    """Build the compact critic prompt with the plan, request and candidates delimited."""
    request = state.get("request") or {}
    draft = state.get("draft") or {}
    candidates = [item for item in (state.get("candidates") or []) if isinstance(item, dict)]
    limit = get_max_critic_swaps() if max_swaps is None else max_swaps
    stop_lines = [
        f"{number}. name={json.dumps(str(stop.get('name') or ''))} "
        f"kind={stop.get('kind')} area={json.dumps(str(stop.get('area') or ''))} "
        f"time_slot={stop.get('time_slot')}"
        for number, _, _, _, stop in iter_stops(draft)
    ]
    candidate_lines = [
        f"{candidate.get('id')}. {json.dumps(str(candidate.get('name') or ''))}"
        for candidate in candidates
    ]
    return (
        "You review a finished travel itinerary. Answer with JSON only and nothing else.\n"
        "\n"
        "JSON shape:\n"
        '{"verdict": "ok" or "revise", '
        '"issues": [{"type": "interest_fit"|"variety"|"pacing"|"geography"|"redundant", '
        '"stop": <stop number>, "note": "at most 120 characters"}], '
        '"swaps": [{"remove": <stop number>, "add": <candidate id>}]}\n'
        f"Use at most {limit} swap(s). Use only the stop numbers and candidate ids listed below.\n"
        "Do not invent places, costs, times or sources; the system owns those.\n"
        "\n"
        "<<<REQUEST\n"
        f"interests: {json.dumps(list(request.get('interests') or []))}\n"
        f"style: {request.get('style')}\n"
        f"weather: {_weather_summary(state)}\n"
        f"avoid: {json.dumps(list(request.get('avoid') or []))}\n"
        ">>>END REQUEST\n"
        "\n"
        "<<<PLAN\n"
        + "\n".join(stop_lines) + "\n"
        ">>>END PLAN\n"
        "\n"
        "<<<CANDIDATES\n"
        + "\n".join(candidate_lines) + "\n"
        ">>>END CANDIDATES\n"
    )


# ── Validating a model reply ──────────────────────────────────────────────────

def _clean_note(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    return text[:MAX_ISSUE_NOTE_CHARS]


def _valid_issues(value: Any, numbers: set[int]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    issues: list[dict[str, Any]] = []
    for item in value:
        if len(issues) >= MAX_ISSUES:
            break
        if not isinstance(item, dict):
            continue
        issue_type = item.get("type")
        if issue_type not in ISSUE_TYPES:
            continue
        stop = item.get("stop")
        if type(stop) is not int or stop not in numbers:
            continue
        issues.append({
            "type": issue_type,
            "stop": stop,
            "note": _clean_note(item.get("note")),
        })
    return issues


def _valid_swaps(
    value: Any,
    numbers: set[int],
    candidates_by_id: dict[int, dict[str, Any]],
    avoid: list[str],
    max_swaps: int,
) -> list[dict[str, int]]:
    if not isinstance(value, list):
        return []
    swaps: list[dict[str, int]] = []
    seen_stops: set[int] = set()
    for item in value:
        if len(swaps) >= max_swaps:
            break
        if not isinstance(item, dict):
            continue
        remove = item.get("remove")
        add = item.get("add")
        if type(remove) is not int or remove not in numbers or remove in seen_stops:
            continue
        if type(add) is not int or add not in candidates_by_id:
            continue
        candidate = candidates_by_id[add]
        if not candidate_is_usable(candidate):
            continue
        if _matches_avoid(str(candidate.get("name") or ""), avoid):
            continue
        seen_stops.add(remove)
        swaps.append({"remove": remove, "add": add})
    return swaps


def parse_critic_payload(
    payload: Any,
    *,
    numbers: set[int],
    candidates_by_id: dict[int, dict[str, Any]],
    avoid: list[str],
    max_swaps: int,
) -> dict[str, Any]:
    """Validate a critic reply. Unknown stops and candidates are dropped, not fatal."""
    if not isinstance(payload, dict):
        raise CriticResponseError("the reply was not a JSON object")
    verdict = payload.get("verdict")
    if verdict not in VERDICTS:
        raise CriticResponseError("the reply had no usable verdict")
    issues = _valid_issues(payload.get("issues"), numbers)
    swaps = _valid_swaps(payload.get("swaps"), numbers, candidates_by_id, avoid, max_swaps)
    if verdict == "ok":
        swaps = []
    return {"verdict": verdict, "issues": issues, "swaps": swaps}


# ── The deterministic rules critic ────────────────────────────────────────────

def _best_candidate_for(
    interest: str,
    candidates: list[dict[str, Any]],
    used_ids: set[int],
    used_names: set[str],
    avoid: list[str],
) -> dict[str, Any] | None:
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for candidate in candidates:
        candidate_id = candidate.get("id")
        if not isinstance(candidate_id, int) or candidate_id in used_ids:
            continue
        if not candidate_is_usable(candidate):
            continue
        name_key = _normalise(candidate.get("name"))
        if name_key and name_key in used_names:
            continue
        if _matches_avoid(str(candidate.get("name") or ""), avoid):
            continue
        text = (
            f"{candidate.get('name', '')} {candidate.get('kind') or ''} "
            f"{candidate.get('description', '')} {candidate.get('excerpt', '')}"
        )
        score = interest_score([interest], text, candidate.get("kind"))
        if score > 0:
            scored.append((-score, candidate_id, candidate))
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]))
    return scored[0][2]


def _normalise(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _removal_order(draft: dict[str, Any], interests: list[str]) -> list[int]:
    """Rank stops for removal: most crowded area first, then lowest interest rank."""
    entries = list(iter_stops(draft))
    counts: dict[str, int] = {}
    for _, _, _, _, stop in entries:
        area = str(stop.get("area") or "")
        counts[area] = counts.get(area, 0) + 1
    def sort_key(entry: tuple[int, int, int, dict, dict]) -> tuple[int, int, int]:
        number, _, _, _, stop = entry
        area_count = counts.get(str(stop.get("area") or ""), 0)
        score = interest_score(interests, _stop_text(stop), stop.get("kind"))
        return (-area_count, score, -number)
    return [entry[0] for entry in sorted(entries, key=sort_key)]


def rules_critic_result(state: dict[str, Any], *, max_swaps: int | None = None) -> dict[str, Any]:
    """Deterministic critic: interests no stop covers, swaps from the best candidates."""
    request = state.get("request") or {}
    draft = state.get("draft") or {}
    candidates = [item for item in (state.get("candidates") or []) if isinstance(item, dict)]
    avoid = [str(value) for value in (request.get("avoid") or [])]
    interests = [str(value) for value in (request.get("interests") or [])]
    limit = get_max_critic_swaps() if max_swaps is None else max_swaps

    requested = {interest for interest in canonical_interests(interests)
                 if interest in INTEREST_LEXICON}
    stops = list(iter_stops(draft))
    covered = {
        interest for interest in requested
        if any(interest_score([interest], _stop_text(stop), stop.get("kind")) > 0
               for _, _, _, _, stop in stops)
    }
    uncovered = sorted(requested - covered)

    used_ids = {stop.get("candidate_id") for _, _, _, _, stop in stops
                if isinstance(stop.get("candidate_id"), int)}
    used_names = {_normalise(stop.get("name")) for _, _, _, _, stop in stops}
    removal_pool = _removal_order(draft, interests)

    issues: list[dict[str, Any]] = []
    swaps: list[dict[str, int]] = []
    for interest in uncovered:
        if len(swaps) >= limit or not removal_pool:
            break
        candidate = _best_candidate_for(interest, candidates, used_ids, used_names, avoid)
        if candidate is None:
            continue
        stop_number = removal_pool.pop(0)
        swaps.append({"remove": stop_number, "add": int(candidate["id"])})
        used_ids.add(int(candidate["id"]))
        name_key = _normalise(candidate.get("name"))
        if name_key:
            used_names.add(name_key)
        issues.append({
            "type": "interest_fit",
            "stop": stop_number,
            "note": f"No stop covers {interest}.",
        })
    return {"verdict": "revise" if swaps else "ok", "issues": issues, "swaps": swaps}
