"""
graph/nodes.py — one function per graph node.

Every node receives the full TripState and returns a dict of keys to update.
All model calls go through ask() in llm.py.
Each node logs: node name, short input, short output, seconds taken.
"""
import json
import logging
import os
import re
import time
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from backend.app.candidate_rules import stop_reasons
from backend.app.checks import run_checks
from backend.app.costs import load_costs, minimum_fixed_cost, stop_cost
from backend.app.day_fill import fill_short_days as fill_short_days_plan
from backend.app import critic
from backend.app.fake_model import (
    _clean_excerpt, build_candidate_pool, excerpt_for_stop,
)
from backend.app.graph import trace as trace_log
from backend.app.graph.state import TripState
from backend.app.itinerary import (
    Itinerary, Source, build_draft_prompt, kind_from_name, kind_from_section,
    MIN_CANDIDATES,
)
from backend.app.llm import (
    ModelUnavailableError,
    ask,
    commit_response_cache,
    discard_response_cache,
    format_call_diagnostics,
    last_model_text,
    last_model_info,
    mark_last_call_outcome,
    reset_call_diagnostics,
)
from backend.app.quota import (
    ModelCallLimitReached, UserModelCallLimitReached, record_user_model_call,
)
from backend.app.query_expansions import expand_query
from backend.app.retrieve import (
    INDEX_DIR, IndexMissingError, retrieve, retrieve_activity_passages,
    retrieve_baseline_passages, retrieve_candidate_passages,
)
from backend.app.schemas import TripRequest
from backend.app.text import clean_text
from backend.app.tools import geocode, get_weather

logger = logging.getLogger(__name__)
DRAFT_PASSAGE_K = 8
DURATION_MINUTES_BY_KIND = {"sight": 90, "activity": 90, "food": 60, None: 90}
TIME_SLOTS_BY_POSITION = ("morning", "afternoon", "evening", "evening")
STOP_NAME_STOPWORDS = frozenset({
    "the", "a", "an", "of", "and", "at", "in", "on", "to", "for",
    "visit", "explore", "enjoy", "local", "time", "day", "trip",
})
SUPPORT_TOKEN_RATIO = 0.6
MAX_EXCERPT_CHARS = 200


def _draft_provider_info(state: TripState) -> dict[str, str]:
    if state.get("fake_model") is not None:
        return {"name": "offline", "model": "sample"}
    return last_model_info() or {
        "name": "gemini",
        "model": os.getenv("LLM_MODEL", "gemini-1.5-flash"),
    }


class DraftResponseError(ValueError):
    """A model reply that cannot be interpreted as the compact draft contract."""

    def __init__(self, code: str, detail: str):
        self.code = code
        self.detail = detail
        self.diagnostic = f"{code}: {detail}"
        super().__init__(self.diagnostic)


def _call_model(prompt: str, state: TripState, *, json_mode: bool = False) -> str:
    fake_model = state.get("fake_model")
    if fake_model is not None:
        return fake_model(prompt)
    return ask(
        prompt,
        defer_cache=True,
        cache_enabled=not bool(state.get("no_cache")),
        json_mode=json_mode,
    )

# ── Helpers ───────────────────────────────────────────────────────────────────

def _log(node: str, short_input: str, short_output: str, elapsed: float) -> None:
    logger.info("[%s] in=%r out=%r (%.2fs)", node, short_input, short_output, elapsed)


def _record_trace(
    state: TripState,
    result: dict[str, Any],
    name: str,
    kind: str,
    outcome: str,
    started: float,
    *,
    calls: int = 0,
) -> dict[str, Any]:
    """Attach one safe trace entry (no prompts, keys or user text) to a node result."""
    result["trace"] = trace_log.record(
        state, trace_log.entry(name, kind, outcome, seconds=time.perf_counter() - started, calls=calls)
    )
    return result



def _extract_json(text: str) -> Any:
    """
    Pull the first JSON object out of a model response string.
    Raises ValueError if no valid JSON object is found.
    """
    # Strip markdown fences if present
    text = text.strip()
    if not text:
        raise DraftResponseError("empty", "model response contained no text")
    if text.startswith("```"):
        lines = text.splitlines()
        # drop first and last fence lines
        inner = "\n".join(lines[1:-1]) if lines[-1].startswith("```") else "\n".join(lines[1:])
        text = inner.strip()

    # Find first { … } block
    start = text.find("{")
    if start == -1:
        try:
            json.loads(text)
        except json.JSONDecodeError:
            raise DraftResponseError("not_json", "no JSON object found") from None
        raise DraftResponseError("wrong_shape", "expected a JSON object")
    # Ignore braces inside quoted strings while looking for the first object.
    depth = 0
    in_string = False
    escaped = False
    for i, ch in enumerate(text[start:], start):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError as exc:
                    raise DraftResponseError("not_json", f"malformed JSON ({exc.msg})") from None
    raise DraftResponseError("truncated", "JSON object ended before its closing brace")


def _response_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, DraftResponseError):
        return exc.code, exc.detail
    if isinstance(exc, ValidationError):
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False)
        )
        return "wrong_shape", detail
    return "not_json", "response did not match the expected JSON shape"


# ── Nodes ─────────────────────────────────────────────────────────────────────

def intake(state: TripState) -> TripState:
    """
    Intake node: parse and validate the user's raw input.

    Sends a structured prompt to the LLM, expects JSON matching TripRequest,
    validates it with Pydantic, and returns:
      - {"request": <dict>}           on success
      - {"feedback": [<reason str>]}  on any failure (never raises)
    """
    t0 = time.perf_counter()
    node = "intake"
    user_input = state.get("user_input", {})

    if state.get("request") is not None:
        try:
            req = TripRequest.model_validate(state["request"])
            result = req.model_dump()
            _log(node, "structured request", str(result)[:80], time.perf_counter() - t0)
            return _record_trace(
                state, {"request": result}, "intake", trace_log.MODEL, "trip request validated", t0,
            )
        except ValidationError as exc:
            reason = str(exc)
            _log(node, "structured request", f"feedback: {reason[:80]}", time.perf_counter() - t0)
            return _record_trace(
                state, {"feedback": [reason]}, "intake", trace_log.MODEL, "trip request rejected", t0,
            )

    prompt = (
        "You are a trip-planning assistant. "
        "Parse the user's trip request and return ONLY a JSON object "
        "(no markdown, no explanation) with exactly these fields:\n"
        "  destination  — one of: Jaipur, Chennai, Goa\n"
        "  days         — integer 1–7\n"
        "  budget       — positive number (INR)\n"
        "  interests    — non-empty list of strings\n"
        "  style        — one of: relaxed, packed\n"
        "  start_date   — optional ISO date (YYYY-MM-DD) if the user gave one; "
        "otherwise null\n"
        "  avoid        — optional list of place names to avoid; otherwise []\n\n"
        f"User input:\n{json.dumps(user_input, ensure_ascii=False)}"
    )

    short_in = str(user_input)[:80]

    reset_call_diagnostics()
    try:
        raw = _call_model(prompt, state)
        data = _extract_json(raw)
        req = TripRequest.model_validate(data)
        commit_response_cache()
        result = req.model_dump()
        elapsed = time.perf_counter() - t0
        _log(node, short_in, str(result)[:80], elapsed)
        return _record_trace(
            state, {"request": result}, "intake", trace_log.MODEL, "trip request validated", t0, calls=1,
        )

    except ModelUnavailableError as exc:
        discard_response_cache()
        reason = exc.diagnostic or "Model provider request failed."
        result = {
            "feedback": [reason],
            "draft_error": reason,
            "draft_failure_type": "provider",
        }
        if state.get("debug_save") and last_model_text() is not None:
            result["debug_raw_response"] = last_model_text()
        _log(node, short_in, f"feedback: {reason[:80]}", time.perf_counter() - t0)
        return _record_trace(
            state, result, "intake", trace_log.MODEL, "trip request could not be read", t0,
        )

    except (ValidationError, ValueError, KeyError, json.JSONDecodeError) as exc:
        discard_response_cache()
        category, detail = _response_error(exc)
        diagnostic = mark_last_call_outcome(f"{category}: {detail}")
        if diagnostic.startswith("No model provider call was made"):
            diagnostic = f"{category}: {detail}"
        reason = f"Invalid model response ({diagnostic})"
        elapsed = time.perf_counter() - t0
        _log(node, short_in, f"feedback: {reason[:80]}", elapsed)
        result = {"feedback": [reason], "draft_error": reason}
        if state.get("debug_save") and last_model_text() is not None:
            result["debug_raw_response"] = last_model_text()
        return _record_trace(
            state, result, "intake", trace_log.MODEL, "trip request could not be read", t0,
        )


def retrieve_node(state: TripState) -> TripState:
    """Retrieve guide passages for the validated destination and interests."""
    t0 = time.perf_counter()
    if not INDEX_DIR.exists():
        raise IndexMissingError("Guide index directory is missing")
    request = state.get("request")
    if not request:
        _log("retrieve", "no request", "skipped", time.perf_counter() - t0)
        return state

    destination = request["destination"]
    interests = request.get("interests", [])
    query = " ".join([destination, *interests])
    queries = [query, *interests]
    food_words = {"food", "eat", "restaurant", "cuisine", "dining"}
    if any(
        interest_word.casefold() in food_words
        for interest in interests
        for interest_word in re.findall(r"[a-z]+", interest.casefold())
    ):
        queries.append("restaurants eat dining cuisine")
    original_queries = list(queries)
    expanded_queries = [
        expanded for expanded in (
            " ".join([destination, expand_query(interests, destination)]),
            *(expand_query([interest], destination) for interest in interests),
        )
        if expanded and expanded not in original_queries
    ]
    queries.extend(dict.fromkeys(expanded_queries))
    ranked = []
    for query_index, retrieval_query in enumerate(queries):
        for rank, passage in enumerate(
            retrieve(destination, retrieval_query, k=DRAFT_PASSAGE_K), start=1
        ):
            ranked.append((query_index >= len(original_queries), rank, query_index, passage))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    passages = []
    seen = set()
    for _, _, _, passage in ranked:
        key = (
            passage.get("source_name"), passage.get("source_url"),
            passage.get("section"), passage.get("text"),
        )
        if key not in seen:
            seen.add(key)
            passages.append(passage)
    primary_passage_count = len(passages)
    interest_passages = list(passages)
    baseline_passages = retrieve_baseline_passages(destination)
    for passage in baseline_passages:
        key = (
            passage.get("source_name"), passage.get("source_url"),
            passage.get("section"), passage.get("text"),
        )
        if key not in seen:
            seen.add(key)
            passages.append(passage)
    fake_model = state.get("fake_model")
    if fake_model is not None:
        backfill = retrieve_activity_passages(destination, interests)
        for passage in backfill:
            key = (
                passage.get("source_name"), passage.get("source_url"),
                passage.get("section"), passage.get("text"),
            )
            if key not in seen:
                seen.add(key)
                passages.append(passage)
        fake_model.set_passages(passages, primary_count=primary_passage_count)
    candidate_passages = retrieve_candidate_passages(destination)
    candidates = build_candidate_pool(
        interest_passages, baseline_passages,
        passages + candidate_passages, destination, interests,
        diet=str(request.get("diet") or "any"),
        with_children=bool(request.get("with_children")),
    )
    if fake_model is not None:
        fake_model.set_candidates(candidates)
    result = dict(state)
    result["passages"] = passages
    result["candidates"] = candidates
    result["interest_passage_count"] = primary_passage_count
    _log("retrieve", query[:80], f"{len(passages)} passages", time.perf_counter() - t0)
    return _record_trace(
        state, result, "retrieval", trace_log.TOOL, f"{len(passages)} guide passages", t0,
    )


def fetch_node(state: TripState) -> TripState:
    """Fetch live weather (when a start date exists) and city cost estimates."""
    t0 = time.perf_counter()
    request = state.get("request")
    if not request:
        _log("fetch", "no request", "skipped", time.perf_counter() - t0)
        return state

    city = request["destination"]
    days = request["days"]
    start_date = request.get("start_date")

    if start_date:
        try:
            weather = get_weather(city, start_date, days)
        except Exception as exc:  # the tool should not raise; never break the graph
            logger.exception("Weather tool raised unexpectedly")
            weather = {
                "available": False,
                "reason": f"Weather lookup failed: {exc}",
                "days": [],
            }
    else:
        weather = {
            "available": False,
            "reason": "No start date provided; weather not fetched.",
            "days": [],
        }

    try:
        city_costs = load_costs(city)
    except Exception as exc:  # cost data must never break the graph
        logger.exception("Cost lookup raised unexpectedly")
        city_costs = {"available": False, "reason": str(exc), "complete": False}

    fake_model = state.get("fake_model")
    if fake_model is not None:
        fake_model.set_costs(city_costs)
        fake_model.set_weather(weather)

    result = dict(state)
    result["live_data"] = {"weather": weather, "costs": city_costs, "city": city}
    _log(
        "fetch",
        f"{city} start={start_date}",
        f"weather={weather['available']} costs_complete={city_costs.get('complete')}",
        time.perf_counter() - t0,
    )
    outcome = (
        f"weather {'loaded' if weather['available'] else 'unavailable'}; "
        f"costs {'complete' if city_costs.get('complete') else 'incomplete'}"
    )
    return _record_trace(state, result, "weather", trace_log.TOOL, outcome, t0)


def _support_tokens(value: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", value.casefold())
    result = []
    for token in tokens:
        if token in STOP_NAME_STOPWORDS:
            continue
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith(("ches", "shes", "sses", "xes", "zes")):
            token = token[:-2]
        elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        result.append(token)
    return result


def support_check(stop_name: str, passage_text: str) -> bool:
    """Check whether passage text supports the normalized stop name."""
    name_tokens = _support_tokens(stop_name)
    passage_tokens = _support_tokens(passage_text)
    if not name_tokens or not passage_tokens:
        return False
    words = passage_tokens
    name_words = name_tokens
    phrase_found = any(
        words[index:index + len(name_words)] == name_words
        for index in range(len(words) - len(name_words) + 1)
    )
    present = set(passage_tokens)
    return phrase_found or sum(token in present for token in name_tokens) / len(name_tokens) >= SUPPORT_TOKEN_RATIO


def _support_score(stop_name: str, passage_text: str) -> float:
    name_tokens = _support_tokens(stop_name)
    if not name_tokens:
        return 0.0
    present = set(_support_tokens(passage_text))
    return sum(token in present for token in name_tokens) / len(name_tokens)


def _support_excerpt(stop_name: str, passage_text: str) -> str:
    """Choose the strongest-overlap complete sentence, up to the excerpt limit."""
    name_tokens = set(_support_tokens(stop_name))
    sentences = re.split(r"(?<=[.!?])\s+|\n+", passage_text.strip())
    ranked = sorted(
        ((sum(token in set(_support_tokens(sentence)) for token in name_tokens), index, sentence.strip())
         for index, sentence in enumerate(sentences)),
        key=lambda item: (-item[0], item[1]),
    )
    for overlap, _, sentence in ranked:
        if overlap and len(sentence) <= MAX_EXCERPT_CHARS:
            cleaned = re.sub(
                rf"^\s*(?:[-*•]\s*)?{re.escape(stop_name)}\s*[—–-]\s*",
                "", clean_text(sentence), count=1, flags=re.IGNORECASE,
            )
            return _clean_excerpt(cleaned, MAX_EXCERPT_CHARS)
    return ""


def _budget_infeasible(state: TripState, request: dict[str, Any]) -> dict[str, Any] | None:
    """Return fixed-cost infeasibility details when the budget cannot cover them."""
    costs = (state.get("live_data") or {}).get("costs") or {}
    minimum = minimum_fixed_cost(costs, int(request.get("days") or 0))
    if minimum is None:
        return None
    budget = float(request.get("budget") or 0)
    if minimum <= budget:
        return None
    days = int(request.get("days") or 0)
    day_word = "day" if days == 1 else "days"
    notice = (
        f"This budget is below the estimated minimum of INR {minimum:,.0f} "
        f"for {days} {day_word} (transport, meals and a budget stay). "
        "Try fewer days or a higher budget."
    )
    return {"minimum_budget_inr": minimum, "notice": notice}


def draft_node(state: TripState) -> TripState:
    """Create and verify a structured itinerary draft from retrieved evidence."""
    t0 = time.perf_counter()
    request = state.get("request")
    if not request:
        _log("draft", "no request", "skipped", time.perf_counter() - t0)
        return state

    infeasible = _budget_infeasible(state, request)
    if infeasible is not None:
        result = dict(state)
        result["draft"] = None
        result["budget_infeasible"] = infeasible
        result["feedback"] = list(state.get("feedback") or [])
        _log(
            "draft",
            request["destination"],
            f"skipped: budget below INR {infeasible['minimum_budget_inr']:,.0f} minimum",
            time.perf_counter() - t0,
        )
        return _record_trace(
            state, result, "draft", trace_log.MODEL, "skipped: budget below the minimum cost", t0,
        )

    try:
        validated, candidate_issues = _create_draft(state)
        result = dict(state)
        result["draft"] = validated
        result["provider_info"] = _draft_provider_info(state)
        result["candidate_issues"] = candidate_issues
        _log("draft", request["destination"], f"{len(validated['days'])} days", time.perf_counter() - t0)
        provider = result["provider_info"].get("name", "model")
        return _record_trace(
            state, result, "draft", trace_log.MODEL,
            f"{len(validated['days'])} days drafted with {provider}", t0, calls=1,
        )
    except ModelUnavailableError as exc:
        discard_response_cache()
        result = dict(state)
        result["draft"] = None
        result["draft_error"] = exc.diagnostic or "Model provider request failed."
        result["draft_failure_type"] = "provider"
        result["feedback"] = [*state.get("feedback", []), result["draft_error"]]
        if state.get("debug_save") and last_model_text() is not None:
            result["debug_raw_response"] = last_model_text()
        _log("draft", request["destination"], "provider failure", time.perf_counter() - t0)
        return _record_trace(
            state, result, "draft", trace_log.MODEL, "draft failed: provider unavailable", t0, calls=1,
        )
    except (ValidationError, ValueError, KeyError, json.JSONDecodeError) as exc:
        result = dict(state)
        result["draft"] = None
        category, detail = _response_error(exc)
        diagnostic = mark_last_call_outcome(f"{category}: {detail}")
        if diagnostic.startswith("No model provider call was made"):
            diagnostic = f"{category}: {detail}"
        result["draft_error"] = f"Draft response was {diagnostic}."
        result["feedback"] = [
            *state.get("feedback", []),
            f"Draft could not be created: {category}: {detail} ({diagnostic}).",
        ]
        if state.get("debug_save") and last_model_text() is not None:
            result["debug_raw_response"] = last_model_text()
        _log("draft", request["destination"], "invalid JSON", time.perf_counter() - t0)
        return _record_trace(
            state, result, "draft", trace_log.MODEL, "draft failed: the reply could not be read", t0, calls=1,
        )


def locate_node(state: TripState) -> TripState:
    """Add real coordinates to stops when the optional geocoder can find them."""
    t0 = time.perf_counter()
    draft = state.get("draft")
    request = state.get("request") or {}
    if draft is None:
        _log("locate", "no draft", "skipped", time.perf_counter() - t0)
        return state

    located = dict(draft)
    city = request.get("destination", draft.get("city", ""))
    located_days = []
    count = 0
    for day in draft.get("days", []):
        located_day = dict(day)
        located_stops = []
        for stop in day.get("stops", []):
            located_stop = dict(stop)
            point = geocode(str(stop.get("name", "")), city)
            if point is None:
                located_stop["lat"] = None
                located_stop["lon"] = None
            else:
                located_stop["lat"], located_stop["lon"] = point
                count += 1
            located_stops.append(located_stop)
        located_day["stops"] = located_stops
        located_days.append(located_day)
    located["days"] = located_days
    result = dict(state)
    result["draft"] = located
    _log("locate", city, f"{count} stops located", time.perf_counter() - t0)
    return _record_trace(
        state, result, "locate", trace_log.TOOL, f"{count} stops placed on the map", t0,
    )


def _optional_text(value: Any, path: str, notes: list[str]) -> str:
    """Return a usable optional string, or drop unusable values with a note."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    notes.append(f"Dropped unusable optional field {path}.")
    return ""


def _optional_assumptions(value: Any, notes: list[str]) -> list[str]:
    """Coerce the optional assumptions list into strings, dropping the rest."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, list):
        assumptions: list[str] = []
        for index, item in enumerate(value):
            if isinstance(item, str):
                text = item.strip()
            elif isinstance(item, bool):
                text = "true" if item else "false"
            elif isinstance(item, (int, float)):
                text = str(item)
            else:
                notes.append(f"Dropped unusable optional field assumptions[{index}].")
                continue
            if text:
                assumptions.append(text)
        return assumptions
    notes.append("Dropped unusable optional field assumptions.")
    return []


def _optional_id_list(value: Any, path: str, notes: list[str]) -> list[int]:
    """Keep numeric passage ids from an optional list, dropping the rest."""
    if value is None:
        return []
    if not isinstance(value, list):
        notes.append(f"Dropped unusable optional field {path}.")
        return []
    ids: list[int] = []
    usable = True
    for item in value:
        if isinstance(item, bool):
            usable = False
            continue
        if isinstance(item, int):
            ids.append(item)
        elif isinstance(item, float) and item.is_integer():
            ids.append(int(item))
        else:
            usable = False
    if not usable:
        notes.append(f"Dropped unusable optional field {path}.")
    return sorted(set(ids))


def _candidate_kind(candidate: dict[str, Any]) -> str | None:
    """Resolve a candidate's stop kind from its guide section or name."""
    return candidate.get("kind") or kind_from_name(
        f"{candidate.get('name', '')} {candidate.get('description', '')} {candidate.get('excerpt', '')}"
    )


def _excerpt_key(value: Any) -> str:
    """Normalise an excerpt so repeated excerpts can be spotted."""
    return re.sub(
        r"[^a-z0-9]+", " ", _clean_excerpt(str(value), MAX_EXCERPT_CHARS).casefold()
    ).strip()


def _candidate_stop(
    candidate: dict[str, Any],
    candidate_id: int,
    costs: dict[str, Any],
    position: int,
    *,
    notes: str = "",
    outdoor: bool | None = None,
) -> dict[str, Any] | None:
    """Complete one stop from guide candidate data exactly as drafting does."""
    kind = _candidate_kind(candidate)
    if kind not in DURATION_MINUTES_BY_KIND:
        return None
    passage_id = int(candidate["passage_id"])
    cost, cost_source = stop_cost(candidate, costs)
    return {
        "name": candidate["name"],
        "candidate_id": candidate_id,
        "area": candidate["area"],
        "kind": kind,
        "outdoor": outdoor,
        "passage_ids": [passage_id],
        "notes": str(notes).strip(),
        "time_slot": TIME_SLOTS_BY_POSITION[
            min(position, len(TIME_SLOTS_BY_POSITION) - 1)
        ],
        "duration_minutes": DURATION_MINUTES_BY_KIND[kind],
        "est_cost_inr": cost,
        "cost_source": cost_source,
        "sources": [Source.model_validate(candidate["source"]).model_dump()],
        "unverified": False,
        "excerpt": _clean_excerpt(str(candidate.get("excerpt", "")), MAX_EXCERPT_CHARS),
        "lat": None,
        "lon": None,
    }


def _parse_and_validate_draft(raw: str, state: TripState) -> tuple[dict, list[str]]:
    """Validate the compact model reply and fill system-owned itinerary fields."""
    request = state.get("request") or {}
    payload = _extract_json(raw)
    if not isinstance(payload, dict):
        raise DraftResponseError("wrong_shape", "expected a JSON object")
    payload = dict(payload)
    if "city" not in payload and "destination" in payload:
        payload["city"] = payload["destination"]
    if "days" not in payload and "itinerary" in payload:
        payload["days"] = payload["itinerary"]
    if "days" not in payload:
        raise DraftResponseError("wrong_shape", "missing field: days")
    if not isinstance(payload["days"], list):
        raise DraftResponseError("wrong_shape", "field days must be a list")
    requested_days = int(request.get("days", 0))
    if len(payload["days"]) != requested_days:
        raise DraftResponseError(
            "wrong_shape", f"expected {requested_days} days, got {len(payload['days'])}"
        )

    start_value = request.get("start_date")
    start_date = date.fromisoformat(str(start_value)) if start_value else None
    live_data = state.get("live_data") or {}
    costs = live_data.get("costs") or load_costs(request["destination"])
    passages = state.get("passages") or []
    candidates = state.get("candidates") or []
    candidate_mode = len(candidates) >= MIN_CANDIDATES and state.get("fake_model") is None
    candidates_by_id = {item["id"]: item for item in candidates}
    used_candidate_ids: set[int] = set()
    seen_candidate_excerpts: set[str] = set()
    candidate_issues: list[str] = []
    optional_notes: list[str] = []
    completed_days = []
    for day_index, raw_day in enumerate(payload["days"], start=1):
        if not isinstance(raw_day, dict):
            raise DraftResponseError("wrong_shape", f"days[{day_index - 1}] must be an object")
        if "stops" not in raw_day:
            raise DraftResponseError(
                "wrong_shape",
                f"days[{day_index - 1}] missing fields: stops",
            )
        if not isinstance(raw_day["stops"], list):
            raise DraftResponseError("wrong_shape", f"days[{day_index - 1}].stops must be a list")

        completed_stops = []
        for stop_index, raw_stop in enumerate(raw_day["stops"]):
            path = f"days[{day_index - 1}].stops[{stop_index}]"
            if not isinstance(raw_stop, dict):
                raise DraftResponseError("wrong_shape", f"{path} must be an object")
            if candidate_mode:
                candidate_id = raw_stop.get("candidate_id")
                if type(candidate_id) is not int or candidate_id not in candidates_by_id:
                    continue
                candidate = candidates_by_id[candidate_id]
                if _candidate_kind(candidate) not in DURATION_MINUTES_BY_KIND:
                    continue
                excerpt_key = _excerpt_key(candidate.get("excerpt", ""))
                duplicate_reason = None
                if candidate_id in used_candidate_ids:
                    duplicate_reason = f"Day {day_index}, {candidate['name']} reuses candidate {candidate_id}."
                elif excerpt_key and excerpt_key in seen_candidate_excerpts:
                    duplicate_reason = f"Day {day_index}, {candidate['name']} repeats another stop's excerpt."
                if duplicate_reason:
                    candidate_issues.append(
                        f"{duplicate_reason} It was removed; choose a replacement candidate from the numbered list."
                    )
                    continue
                notes = _optional_text(
                    raw_stop.get("notes"), f"{path}.notes", optional_notes
                )
                outdoor = raw_stop.get("outdoor")
                if type(outdoor) is not bool:
                    outdoor = None
                used_candidate_ids.add(candidate_id)
                if excerpt_key:
                    seen_candidate_excerpts.add(excerpt_key)
                completed_stop = _candidate_stop(
                    candidate, candidate_id, costs, len(completed_stops),
                    notes=notes, outdoor=outdoor,
                )
                if completed_stop is not None:
                    completed_stop["reasons"] = stop_reasons(request, completed_stop)
                completed_stops.append(completed_stop)
                continue
            name = raw_stop.get("name")
            if not isinstance(name, str) or not name.strip():
                raise DraftResponseError("wrong_shape", f"{path} missing fields: name")
            name = name.strip()
            passage_ids = _optional_id_list(
                raw_stop.get("passage_ids"), f"{path}.passage_ids", optional_notes
            )
            kind = raw_stop.get("kind")
            if kind is not None and kind not in ("sight", "activity", "food"):
                optional_notes.append(f"Dropped unusable optional field {path}.kind.")
                kind = None
            notes = _optional_text(raw_stop.get("notes"), f"{path}.notes", optional_notes)
            area = _optional_text(raw_stop.get("area"), f"{path}.area", optional_notes) or str(
                request.get("destination") or ""
            )
            outdoor = raw_stop.get("outdoor")
            if outdoor is not None and not isinstance(outdoor, bool):
                optional_notes.append(f"Dropped unusable optional field {path}.outdoor.")
                outdoor = None
            valid_ids = sorted({value for value in passage_ids if 1 <= value <= len(passages)})
            if state.get("fake_model") is None:
                valid_ids = [
                    passage_id for passage_id in valid_ids
                    if support_check(name, str(passages[passage_id - 1].get("text", "")))
                ]
                if not valid_ids:
                    supporting = [
                        (index, passage)
                        for index, passage in enumerate(passages, start=1)
                        if support_check(name, str(passage.get("text", "")))
                    ]
                    if supporting:
                        best_id, _ = max(
                            supporting,
                            key=lambda item: _support_score(name, str(item[1].get("text", ""))),
                        )
                        valid_ids = [best_id]
            support_text = str(passages[valid_ids[0] - 1].get("text", "")) if valid_ids else ""
            section_kind = (
                kind_from_section(passages[valid_ids[0] - 1].get("section"))
                if valid_ids else None
            )
            if state.get("fake_model") is None:
                resolved_kind = section_kind or kind_from_name(f"{name} {support_text}")
            else:
                resolved_kind = section_kind or kind or kind_from_name(f"{name} {support_text}")
            offline_candidate_id = raw_stop.get("candidate_id")
            if state.get("fake_model") is None or type(offline_candidate_id) is not int or not any(
                candidate.get("id") == offline_candidate_id and candidate.get("name") == name
                for candidate in candidates
            ):
                offline_candidate_id = None
            completed_stop = {
                **raw_stop,
                "candidate_id": offline_candidate_id,
                "name": name,
                "area": area,
                "notes": notes,
                "outdoor": outdoor,
                "passage_ids": valid_ids,
                "kind": resolved_kind,
                "time_slot": TIME_SLOTS_BY_POSITION[
                    min(len(completed_stops), len(TIME_SLOTS_BY_POSITION) - 1)
                ],
                "duration_minutes": DURATION_MINUTES_BY_KIND.get(resolved_kind, 90),
                "est_cost_inr": 0.0,
                "cost_source": "default",
                "sources": [
                    Source(
                        source_name=passages[passage_id - 1]["source_name"],
                        source_url=passages[passage_id - 1]["source_url"],
                        section=passages[passage_id - 1]["section"],
                    ).model_dump()
                    for passage_id in valid_ids
                ],
                "unverified": not valid_ids,
                "excerpt": (
                    _support_excerpt(name, str(passages[valid_ids[0] - 1].get("text", "")))
                    if valid_ids and state.get("fake_model") is None
                    else excerpt_for_stop(name, passages[valid_ids[0] - 1], request["destination"])
                    if valid_ids else ""
                ),
                "lat": None,
                "lon": None,
            }
            completed_stop["unverified"] = (
                not completed_stop["sources"]
                or (state.get("fake_model") is None and resolved_kind is None)
            )
            completed_stop["reasons"] = stop_reasons(request, completed_stop)
            cost, cost_source = stop_cost(completed_stop, costs)
            completed_stop["est_cost_inr"] = cost
            completed_stop["cost_source"] = cost_source
            completed_stops.append(completed_stop)
        day_value = raw_day.get("day", day_index)
        if isinstance(day_value, bool) or not isinstance(day_value, int) or day_value <= 0:
            day_value = day_index
        completed_days.append({
            "day": day_value,
            "date": (start_date + timedelta(days=day_index - 1)).isoformat() if start_date else None,
            "stops": completed_stops,
        })

    assumptions = _optional_assumptions(payload.get("assumptions"), optional_notes)
    assumptions.extend(optional_notes)
    vegetarian_food_count = sum(
        1 for candidate in candidates if _candidate_kind(candidate) == "food"
    )
    few_vegetarian_food = (
        request.get("diet") == "vegetarian"
        and vegetarian_food_count < int(request.get("days") or 0)
    )
    if few_vegetarian_food:
        assumption = "Our guides list few vegetarian-specific places here; check menus before you go."
        if assumption not in assumptions:
            assumptions.append(assumption)
    if not passages:
        assumption = "Little guide material was found for this request, so suggestions are unverified."
        if assumption not in assumptions:
            assumptions.append(assumption)
    completed_payload = {
        "city": request["destination"],
        "days": completed_days,
        "total_est_cost_inr": sum(
            stop["est_cost_inr"] for day in completed_days for stop in day["stops"]
        ),
        "assumptions": assumptions,
    }
    try:
        return Itinerary.model_validate(completed_payload).model_dump(mode="json"), candidate_issues
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False)
        )
        raise DraftResponseError("wrong_shape", details) from None


def _create_draft(
    state: TripState,
    feedback: list[str] | None = None,
    previous_draft: dict | None = None,
) -> tuple[dict, list[str]]:
    """Ask for an itinerary and return its validated, source-enriched form."""
    reset_call_diagnostics()
    raw = _call_model(
        build_draft_prompt(state, feedback, previous_draft), state, json_mode=True
    )
    try:
        validated, candidate_issues = _parse_and_validate_draft(raw, state)
    except Exception:
        discard_response_cache()
        raise
    commit_response_cache()
    return validated, candidate_issues


def fill_short_days_node(state: TripState) -> TripState:
    """Fill days below the pace target from unused guide candidates before checks."""
    t0 = time.perf_counter()
    draft = state.get("draft")
    if not isinstance(draft, dict):
        result = dict(state)
        _log("fill", "draft", "skipped: no draft", time.perf_counter() - t0)
        return _record_trace(state, result, "fill short days", trace_log.CODE, "skipped: no draft", t0)
    filled, info = fill_short_days_plan(state, draft)
    result = dict(state)
    result["draft"] = filled
    result["short_days"] = bool(info.get("still_short"))
    added = int(info.get("added") or 0)
    outcome = f"added {added} stop(s)" if added else "no unused guide places fit"
    _log("fill", str((state.get("request") or {}).get("destination") or ""), outcome, time.perf_counter() - t0)
    return _record_trace(state, result, "fill short days", trace_log.CODE, outcome, t0)


def check_node(state: TripState) -> TripState:
    """Run all deterministic checks and collect actionable revision feedback."""
    t0 = time.perf_counter()
    if state.get("draft") is None and state.get("budget_infeasible"):
        result = dict(state)
        result["checks"] = []
        result["feedback"] = list(state.get("feedback") or [])
        result["unresolved"] = list(state.get("unresolved") or [])
        _log("check", "draft", "skipped: infeasible budget", time.perf_counter() - t0)
        return _record_trace(
            state, result, "hard checks", trace_log.CODE, "skipped: infeasible budget", t0,
        )
    checks = run_checks(state)
    candidate_issues = state.get("candidate_issues") or []
    candidate_issue_revision_done = bool(state.get("candidate_issue_revision_done"))
    if candidate_issues and not candidate_issue_revision_done:
        checks.append({
            "name": "candidate_selection",
            "passed": False,
            "reason": " ".join(candidate_issues),
        })
    feedback = [
        item["reason"] for item in checks
        if not item["passed"] and not item["reason"].lower().startswith("skipped:")
    ]
    result = dict(state)
    result["checks"] = checks
    result["feedback"] = feedback
    result["candidate_issue_revision_done"] = candidate_issue_revision_done or bool(candidate_issues)
    _log("check", "draft", f"{len(feedback)} failing checks", time.perf_counter() - t0)
    passed = sum(1 for item in checks if item["passed"])
    return _record_trace(
        state, result, "hard checks", trace_log.CODE,
        f"{passed} of {len(checks)} checks passed", t0,
    )


def _critic_record(
    setting: str,
    *,
    verdict: str | None = None,
    skipped: str | None = None,
    issues: list | None = None,
    swaps: list | None = None,
) -> dict[str, Any]:
    """One serialisable critic record shared by state, the result and saved trips."""
    return {
        "setting": setting,
        "verdict": verdict,
        "skipped": skipped,
        "issues": list(issues or []),
        "swaps": list(swaps or []),
        "applied": [],
        "rejected": [],
    }


def _llm_critic_reply(state: TripState, max_swaps: int) -> tuple[dict | None, str | None]:
    """Ask the model for a critic reply through the shared path; return (payload, skip note)."""
    request = state.get("request") or {}
    draft = state.get("draft") or {}
    candidates = [item for item in (state.get("candidates") or []) if isinstance(item, dict)]
    candidates_by_id = {
        int(item["id"]): item for item in candidates if isinstance(item.get("id"), int)
    }
    user_id = state.get("user_id")
    reset_call_diagnostics()
    try:
        if user_id is not None:
            record_user_model_call(int(user_id))
        raw = _call_model(
            critic.build_critic_prompt(state, max_swaps=max_swaps), state, json_mode=True
        )
        payload = critic.parse_critic_payload(
            _extract_json(raw),
            numbers=critic.stop_numbers(draft),
            candidates_by_id=candidates_by_id,
            avoid=[str(value) for value in (request.get("avoid") or [])],
            max_swaps=max_swaps,
        )
        commit_response_cache()
    except (ModelCallLimitReached, UserModelCallLimitReached):
        discard_response_cache()
        return None, "the daily model call limit was reached"
    except ModelUnavailableError:
        discard_response_cache()
        return None, "the critic model was unavailable"
    except (critic.CriticResponseError, ValidationError, ValueError, KeyError, json.JSONDecodeError):
        discard_response_cache()
        return None, "the critic reply could not be read"
    return payload, None


def _critic_outcome(record: dict[str, Any]) -> str:
    """One-line summary of a critic round for the trace."""
    issues = len(record.get("issues") or [])
    swaps = len(record.get("swaps") or [])
    if record.get("verdict") == "revise":
        return f"revise: {issues} issues, {swaps} swaps proposed"
    return f"ok: {issues} issues"


def critic_node(state: TripState) -> TripState:
    """Optionally review a passing plan and record issues and proposed swaps."""
    t0 = time.perf_counter()
    result = dict(state)
    setting = critic.effective_critic_setting(state)
    draft = state.get("draft")
    calls = 0
    if setting == "off":
        record = _critic_record("off")
        outcome = "off"
    elif not isinstance(draft, dict):
        record = _critic_record(setting, skipped="there is no draft to critique")
        outcome = f"skipped: {record['skipped']}"
    else:
        ready, note = critic.critic_ready(state)
        if not ready:
            record = _critic_record(setting, skipped=note)
            outcome = f"skipped: {note}"
        elif setting == "rules":
            payload = critic.rules_critic_result(state, max_swaps=critic.get_max_critic_swaps())
            record = _critic_record(
                setting, verdict=payload["verdict"],
                issues=payload["issues"], swaps=payload["swaps"],
            )
            outcome = _critic_outcome(record)
        else:
            payload, skip_note = _llm_critic_reply(state, critic.get_max_critic_swaps())
            if skip_note is not None:
                record = _critic_record(setting, skipped=skip_note)
                outcome = f"skipped: {skip_note}"
            else:
                calls = 1
                record = _critic_record(
                    setting, verdict=payload["verdict"],
                    issues=payload["issues"], swaps=payload["swaps"],
                )
                outcome = _critic_outcome(record)
    result["critic_review"] = record
    kind = trace_log.MODEL if setting == "llm" else trace_log.CODE
    _log("critic", setting, outcome, time.perf_counter() - t0)
    return _record_trace(state, result, "critic", kind, outcome, t0, calls=calls)


def _duplicate_stop_reason(draft: dict[str, Any]) -> str | None:
    """Return a reason when an edited plan repeats a stop name or an excerpt."""
    names: set[str] = set()
    excerpts: set[str] = set()
    for _, _, _, _, stop in critic.iter_stops(draft):
        name_key = re.sub(
            r"[^a-z0-9]+", " ", str(stop.get("name") or "").casefold()
        ).strip()
        if name_key:
            if name_key in names:
                return f"the edited plan repeats the stop {stop.get('name')}"
            names.add(name_key)
        excerpt_key = _excerpt_key(stop.get("excerpt", ""))
        if excerpt_key:
            if excerpt_key in excerpts:
                return f"the edited plan repeats the excerpt for {stop.get('name')}"
            excerpts.add(excerpt_key)
    return None


def _regressed_check_reason(before: list, after: list) -> str | None:
    """Return a reason when an edited plan fails a check that passed before."""
    after_by_name = {
        item.get("name"): item for item in after if isinstance(item, dict)
    }
    for item in before:
        if not isinstance(item, dict) or not item.get("passed"):
            continue
        current = after_by_name.get(item.get("name"))
        if current is None or current.get("passed"):
            continue
        return f"the swap would fail the {item.get('name')} check: {current.get('reason')}"
    return None


def editor_node(state: TripState) -> TripState:
    """Apply critic swaps and keep the edited plan only if every hard check still passes."""
    t0 = time.perf_counter()
    result = dict(state)
    record = dict(state.get("critic_review") or {})
    record.setdefault("applied", [])
    record.setdefault("rejected", [])
    draft = state.get("draft")
    swaps = [swap for swap in (record.get("swaps") or []) if isinstance(swap, dict)]
    if not isinstance(draft, dict) or not swaps:
        result["critic_review"] = record
        _log("editor", "no swaps", "unchanged", time.perf_counter() - t0)
        return _record_trace(state, result, "editor", trace_log.CODE, "no swaps", t0)

    candidates = [item for item in (state.get("candidates") or []) if isinstance(item, dict)]
    candidates_by_id = {
        int(item["id"]): item for item in candidates if isinstance(item.get("id"), int)
    }
    costs = (state.get("live_data") or {}).get("costs") or {}
    edited = json.loads(json.dumps(draft))
    swaps_by_number: dict[int, dict[str, Any]] = {}
    for swap in swaps:
        remove = swap.get("remove")
        if type(remove) is int and remove not in swaps_by_number:
            swaps_by_number[remove] = swap

    replaced = 0
    for number, day_index, stop_index, _, _ in list(critic.iter_stops(edited)):
        swap = swaps_by_number.get(number)
        if swap is None:
            continue
        candidate = candidates_by_id.get(swap.get("add"))
        if candidate is None:
            continue
        new_stop = _candidate_stop(candidate, int(swap["add"]), costs, stop_index)
        if new_stop is None:
            continue
        edited["days"][day_index]["stops"][stop_index] = new_stop
        replaced += 1

    edited["total_est_cost_inr"] = sum(
        float(stop.get("est_cost_inr") or 0)
        for day in edited.get("days", [])
        for stop in day.get("stops", [])
    )
    if replaced != len(swaps_by_number):
        reason = "the swap named a stop or candidate that is not in the plan"
    else:
        reason = _duplicate_stop_reason(edited)
    if reason is None:
        try:
            edited = Itinerary.model_validate(edited).model_dump(mode="json")
        except ValidationError:
            reason = "the edited plan was not a valid itinerary"
    if reason is None:
        checks = run_checks({
            "draft": edited,
            "request": state.get("request") or {},
            "live_data": state.get("live_data") or {},
            "passages": state.get("passages") or [],
        })
        reason = _regressed_check_reason(state.get("checks") or [], checks)

    if reason is not None:
        record["applied"] = []
        record["rejected"] = [
            {**swap, "reason": reason} for swap in swaps_by_number.values()
        ]
        result["critic_review"] = record
        result["draft"] = draft
        _log("editor", f"{len(swaps_by_number)} swaps", f"rejected: {reason}", time.perf_counter() - t0)
        return _record_trace(
            state, result, "editor", trace_log.CODE, f"kept the original: {reason}", t0,
        )

    record["applied"] = list(swaps_by_number.values())
    record["rejected"] = []
    result["critic_review"] = record
    result["draft"] = edited
    _log(
        "editor", f"{len(swaps_by_number)} swaps",
        f"applied {len(swaps_by_number)}", time.perf_counter() - t0,
    )
    return _record_trace(
        state, result, "editor", trace_log.CODE, f"applied {len(swaps_by_number)} swaps", t0,
    )


def revise_node(state: TripState) -> TripState:
    """Ask for a revision and retain the previous draft if parsing fails or model is unavailable."""
    t0 = time.perf_counter()
    previous = state.get("draft")
    result = dict(state)
    calls = 1
    try:
        result["draft"], candidate_issues = _create_draft(
            state, state.get("feedback", []), previous
        )
        result["provider_info"] = _draft_provider_info(state)
        result["candidate_issues"] = candidate_issues
        outcome = "draft revised"
        _log("revise", str(state.get("revisions", 0)), "draft updated", time.perf_counter() - t0)
    except ModelUnavailableError as exc:
        discard_response_cache()
        cause = exc.diagnostic or "model provider request failed"
        short_cause = cause.split(";")[0].strip() if ";" in cause else cause
        result["draft"] = previous
        result["feedback"] = [
            *state.get("feedback", []),
            f"Revision unavailable: {short_cause}",
        ]
        if previous is None:
            result["unresolved"] = [*state.get("unresolved", []), f"Revision unavailable: {short_cause}"]
        outcome = "revision unavailable; previous draft kept"
        _log("revise", str(state.get("revisions", 0)), "model unavailable", time.perf_counter() - t0)
    except (ValidationError, ValueError, KeyError, json.JSONDecodeError) as exc:
        discard_response_cache()
        result["draft"] = previous
        result["feedback"] = [*state.get("feedback", []), f"Revision could not be parsed; previous draft retained: {exc}"]
        outcome = "revision unreadable; previous draft kept"
        _log("revise", str(state.get("revisions", 0)), "previous draft retained", time.perf_counter() - t0)
    result["revisions"] = int(state.get("revisions", 0)) + 1
    return _record_trace(state, result, "revise", trace_log.MODEL, outcome, t0, calls=calls)


def unresolved_node(state: TripState) -> TripState:
    """Record the check reasons that remain after the revision limit."""
    t0 = time.perf_counter()
    result = dict(state)
    result["unresolved"] = list(state.get("feedback", []))
    _log("unresolved", "revision limit", f"{len(result['unresolved'])} issues", time.perf_counter() - t0)
    return _record_trace(
        state, result, "unresolved", trace_log.CODE,
        f"{len(result['unresolved'])} issues remain", t0,
    )
