"""
main.py — FastAPI application entry point.

Endpoints:
  GET  /health        — liveness check
  POST /plan/intake   — parse and validate a trip request via the intake graph
                        (intake, retrieve, fetch). Does not draft an itinerary.
                        Returns the structured TripRequest on success or
                        422 Unprocessable Entity with a reason on failure.
"""
import logging
import json
import os
import time
from datetime import datetime, timedelta, timezone
from collections.abc import Iterator
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi import Request
from pydantic import BaseModel, ValidationError
from starlette.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

from backend.app.auth import Credentials, CurrentUser, current_user, login, logout, register
from backend.app import critic
from backend.app.agent import review as agent_review
from backend.app.graph.build import intake_graph, planning_graph
from backend.app.graph.state import TripState
from backend.app.fake_model import create_fake_model
from backend.app.checks import trip_cost_breakdown
from backend.app.itinerary import attach_weather
from backend.app.llm import ModelUnavailableError, ask
from backend.app.mode import demo_mode_enabled, demo_mode_status, model_key_configured
from backend.app.quota import (
    ModelCallLimitReached,
    UserModelCallLimitReached,
    limit_reached,
    record_user_model_call,
    reserve_user_ask_call,
    reserve_user_multi_run,
    reserve_user_parse_call,
)
from backend.app.retrieve import IndexMissingError, retrieve
from backend.app.guide_qa import (
    ASK_TOP_K, AskBody, ask_guide_enabled, ask_prompt, build_citations, cache_ask,
    cached_ask, clear_ask_cache, extractive_answer, not_covered_answer,
    qualify_passages, verify_model_answer,
)
from backend.app.http_guard import RequestGuardMiddleware
from backend.app.schemas import TripRequest
from backend.app.tools import CITY_COORDS
from backend.app.query_expansions import INTEREST_SUGGESTIONS
from backend.app.trip_parser import (
    ParseTripBody, SUPPORTED_DESTINATIONS, apply_preference_defaults, cache_parse,
    cached_parse, extract_model_object, merge_proposal, missing_fields, model_prompt,
    model_result_values, parse_rules, validate_complete_trip,
)
from backend.app.trips import (
    approve_trip,
    create_trip,
    delete_trip,
    get_trip,
    list_trips,
    parse_save_body,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Trip Planner Agent")

DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def get_cors_origins() -> list[str]:
    configured = os.getenv("CORS_ORIGINS")
    if configured is None:
        return list(DEFAULT_CORS_ORIGINS)
    return [origin.strip() for origin in configured.split(",") if origin.strip()]


app.add_middleware(RequestGuardMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org; "
        "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
}
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    return response


# ── Request / Response models ─────────────────────────────────────────────────

class IntakeRequest(BaseModel):
    """Raw user input submitted from the trip form."""
    user_input: dict


class IntakeResponse(BaseModel):
    """Validated and structured trip request."""
    request: dict


@app.post("/auth/register", status_code=201)
def auth_register(credentials: Credentials):
    return register(credentials)


@app.post("/auth/login")
def auth_login(credentials: Credentials):
    return login(credentials)


@app.post("/auth/logout")
def auth_logout(user: CurrentUser, authorization: str | None = Header(default=None)):
    return logout(user, authorization)


@app.get("/auth/me")
def auth_me(user: CurrentUser):
    return user


@app.post("/trips", status_code=201)
async def save_trip(request: Request, user: CurrentUser):
    body = await parse_save_body(request)
    return create_trip(user, body)


@app.post("/trips/{trip_id}/approve")
def approve_saved_trip(trip_id: int, user: CurrentUser):
    return approve_trip(user, trip_id)


@app.get("/trips")
def saved_trips(user: CurrentUser, status: str | None = None):
    return {"trips": list_trips(user, status)}


@app.get("/trips/{trip_id}")
def saved_trip(trip_id: int, user: CurrentUser):
    return get_trip(user, trip_id)


@app.delete("/trips/{trip_id}", status_code=204)
def remove_trip(trip_id: int, user: CurrentUser):
    delete_trip(user, trip_id)


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    """Liveness check."""
    return {"status": "ok"}


@app.get("/options")
def options():
    """Return the choices used to build a trip request form."""
    demo_mode, mode_source = demo_mode_status()
    forecast_start = datetime.now(timezone.utc).date()
    forecast_end = forecast_start + timedelta(days=15)
    return {
        "cities": ["Jaipur", "Chennai", "Goa"],
        "destinations": [
            {"name": name, "lat": coords[0], "lon": coords[1]}
            for name, coords in CITY_COORDS.items()
        ],
        "styles": ["relaxed", "packed"],
        "day_range": {"min": 1, "max": 7},
        "forecast_window": {
            "start": forecast_start.isoformat(),
            "end": forecast_end.isoformat(),
        },
        "interest_suggestions": list(INTEREST_SUGGESTIONS),
        "demo_mode": demo_mode,
        "mode_source": mode_source,
        "ask_guide_enabled": ask_guide_enabled(),
        "multi_agent_available": model_key_configured() and not demo_mode,
        "login_required": not demo_mode,
        "trips_can_be_saved": True,
    }


@app.post("/parse-trip")
def parse_trip(body: ParseTripBody, authorization: str | None = Header(default=None)):
    """Suggest form values from a short description; planning always needs a separate action."""
    demo = demo_mode_enabled()
    user = current_user(authorization) if authorization and not demo else None
    scope = f"user:{user['id']}" if user else ("demo" if demo else "guest")
    cached = cached_parse(body.text, scope)
    if cached is not None:
        return cached

    proposal, unsupported = parse_rules(body.text)
    mode = "rules"
    message = "That destination isn't available yet" if unsupported else ""
    if not unsupported and any(field in missing_fields(proposal) for field in ("destination", "days", "budget")):
        if demo or user is None:
            pass
        else:
            try:
                reserve_user_parse_call(user["id"])
            except UserModelCallLimitReached as exc:
                message = str(exc)
            else:
                try:
                    raw = ask(model_prompt(body.text, proposal), json_mode=True)
                    raw_object = extract_model_object(raw)
                    proposed_destination = raw_object.get("destination")
                    if proposed_destination is not None and proposed_destination not in SUPPORTED_DESTINATIONS:
                        unsupported = True
                        message = "That destination isn't available yet"
                    else:
                        model_values = model_result_values(raw)
                        proposal = merge_proposal(proposal, model_values)
                        mode = "model"
                except Exception:
                    # Provider and validation details may contain private input; return a calm fallback.
                    logger.warning("Trip description model assistance was unavailable")
                    message = "Some details could not be filled. Please review the form manually."

    proposal = apply_preference_defaults(proposal)
    if unsupported:
        proposal["destination"] = None
    else:
        try:
            proposal = validate_complete_trip(proposal)
        except ValidationError:
            # Partial field suggestions are still useful; the form will show missing fields.
            pass
    result = {
        "request": proposal,
        "missing": missing_fields(proposal),
        "mode": mode,
        "message": message or None,
    }
    cache_parse(body.text, result, scope)
    return result


@app.post("/ask")
def ask_guide(body: AskBody, authorization: str | None = Header(default=None)):
    """Answer a destination question strictly from retrieved guide passages."""
    if not ask_guide_enabled():
        raise HTTPException(
            status_code=404,
            detail="Ask the guide is not available in this deployment.",
        )
    demo = demo_mode_enabled()
    user = current_user(authorization) if authorization and not demo else None
    scope = f"user:{user['id']}" if user else ("demo" if demo else "guest")
    cached = cached_ask(body.destination, body.question, scope)
    if cached is not None:
        return cached

    passages = retrieve(body.destination, body.question, k=ASK_TOP_K)
    qualified = qualify_passages(passages, body.question, body.destination)
    if not qualified:
        result = {
            "answer": not_covered_answer(body.destination, passages),
            "citations": [],
            "mode": "not_covered",
        }
        cache_ask(body.destination, body.question, result, scope)
        return result

    if not demo and user is not None:
        try:
            reserve_user_ask_call(user["id"])
        except UserModelCallLimitReached:
            logger.info("User guide Q&A limit reached; using extractive fallback")
        else:
            try:
                raw = ask(ask_prompt(body.question, body.destination, qualified), json_mode=True)
                verified = verify_model_answer(raw, qualified)
                if verified is not None:
                    answer_text, cited_ids = verified
                    result = {
                        "answer": answer_text,
                        "citations": build_citations(cited_ids, qualified, answer_text),
                        "mode": "model",
                    }
                    cache_ask(body.destination, body.question, result, scope)
                    return result
                logger.info("Guide Q&A model answer failed verification; using extractive fallback")
            except Exception:
                logger.warning("Guide Q&A model call failed; using extractive fallback")

    answer_text, citations, mode, hint = extractive_answer(
        body.question, passages, body.destination
    )
    result = {
        "answer": answer_text or not_covered_answer(body.destination, passages),
        "citations": citations,
        "mode": mode if answer_text else "not_covered",
    }
    if hint:
        result["hint"] = hint
    cache_ask(body.destination, body.question, result, scope)
    return result


@app.post("/plan/intake", response_model=IntakeResponse, status_code=200)
def plan_intake(body: IntakeRequest):
    """
    Run the intake graph on the submitted user input.

    The intake graph stops after fetch, so this endpoint does not draft.

    Returns the validated TripRequest dict on success.
    Returns HTTP 422 with the validation reason(s) on failure.
    """
    initial_state: TripState = {
        "user_input": body.user_input,
        "request": None,
        "passages": [],
        "live_data": {},
        "draft": None,
        "provider_info": None,
        "candidates": [],
        "candidate_issues": [],
        "candidate_issue_revision_done": False,
        "interest_passage_count": 0,
        "feedback": [],
        "revisions": 0,
        "checks": [],
        "unresolved": [],
        "fake_model": None,
        "trace": [],
    }

    result = intake_graph.invoke(initial_state)

    if result.get("feedback"):
        # Join multiple reasons into one message
        reason = "; ".join(result["feedback"])
        raise HTTPException(status_code=422, detail=reason)

    if not result.get("request"):
        raise HTTPException(status_code=422, detail="Failed to parse trip request.")

    return IntakeResponse(request=result["request"])


_STEP_MESSAGES = {
    "intake": "Trip details validated.",
    "retrieve": "Guide passages retrieved.",
    "fetch": "Weather and cost estimates loaded.",
    "draft_itinerary": "Itinerary draft created.",
    "fill_short_days": "Short days checked for unused guide places.",
    "locate": "Stop coordinates looked up.",
    "check": "Draft checks completed.",
    "revise": "Draft revision completed.",
}


def _event(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

def _planning_event_stream(
    request: TripRequest,
    demo: bool = False,
    remaining_calls: int | None = None,
    *,
    critic_flag: bool = False,
    user_id: int | None = None,
    live: bool = False,
    planning_mode: str = "workflow",
    multi_notice: str | None = None,
) -> Iterator[str]:
    fake_model = create_fake_model(request.model_dump()) if demo else None
    critic_setting = (
        "off"
        if planning_mode == "multi_agent"
        else critic.resolve_critic_setting(
            critic_flag, signed_in=user_id is not None, live=live,
        )
    )
    initial_state: TripState = {
        "user_input": request.model_dump(),
        "request": request.model_dump(),
        "passages": [],
        "live_data": {},
        "draft": None,
        "feedback": [],
        "revisions": 0,
        "checks": [],
        "unresolved": [],
        "fake_model": fake_model,
        "critic_review": None,
        "critic_setting": critic_setting,
        "user_id": user_id,
        "trace": [],
    }
    current = dict(initial_state)
    previous = time.perf_counter()
    try:
        updates = planning_graph.stream(initial_state, stream_mode="updates")
        yield from _stream_updates(updates, current, previous)
        infeasible = current.get("budget_infeasible") or {}
        if current.get("draft") is None and infeasible:
            live_data = current.get("live_data") or {}
            weather = live_data.get("weather") or {}
            yield _event("result", {
                "draft": None,
                "notice": infeasible.get("notice"),
                "minimum_budget_inr": infeasible.get("minimum_budget_inr"),
                "weather_status": {
                    "available": bool(weather.get("available")),
                    "reason": weather.get("reason") or "",
                },
                "city_center": {
                    "lat": CITY_COORDS[request.destination][0],
                    "lon": CITY_COORDS[request.destination][1],
                },
                "cost_breakdown": trip_cost_breakdown(
                    {}, request.model_dump(), live_data.get("costs") or {}
                ),
                "checks": current.get("checks", []),
                "revisions": current.get("revisions", 0),
                "unresolved": current.get("unresolved", []),
                "critic": current.get("critic_review"),
                "trace": current.get("trace", []),
                "avoid": request.avoid,
                "with_children": request.with_children,
                "diet": request.diet,
                "costs_are_estimates": True,
                "demo": demo,
                "provider": (current.get("provider_info") or {}).get(
                    "name", "offline" if demo else "gemini"
                ),
                "remaining_calls": remaining_calls,
            })
            return
        if current.get("draft") is None:
            why = current.get("draft_error") or "No itinerary draft was returned by the planning graph."
            logger.warning("Planning ended without a draft: %s", why)
            message = (
                "The planning model is temporarily unavailable. Please retry."
                if current.get("draft_failure_type") == "provider"
                else "The planning model was unable to generate an itinerary. Please retry."
            )
            yield _event("error", {
                "code": "model_unavailable",
                "message": message,
                "retryable": True,
            })
            return
        multi_result = None
        if planning_mode == "multi_agent":
            review_out = agent_review.run_team_review(current)
            current["draft"] = review_out["draft"]
            current["checks"] = review_out["checks"]
            current["trace"] = (current.get("trace") or []) + review_out["trace"]
            current["short_days"] = review_out.get("short_days", current.get("short_days"))
            multi_result = review_out["review"]
            for message in review_out["events"]:
                yield _event("step", {
                    "name": "multi_agent",
                    "message": message,
                    "elapsed_seconds": 0,
                })
        weather = (current.get("live_data") or {}).get("weather") or {}
        notice = multi_notice or (
            "Little guide material was found for this request, so suggestions are unverified"
            if not current.get("passages")
            else None
        )
        yield _event("result", {
            "draft": attach_weather(current.get("draft"), weather),
            "notice": notice,
            "weather_status": {
                "available": bool(weather.get("available")),
                "reason": weather.get("reason") or "",
            },
            "city_center": {
                "lat": CITY_COORDS[request.destination][0],
                "lon": CITY_COORDS[request.destination][1],
            },
            "cost_breakdown": trip_cost_breakdown(
                current.get("draft") or {},
                request.model_dump(),
                (current.get("live_data") or {}).get("costs") or {},
            ),
            "checks": current.get("checks", []),
            "revisions": current.get("revisions", 0),
            "short_days": bool(current.get("short_days")),
            "unresolved": current.get("unresolved", []),
            "critic": current.get("critic_review"),
            "mode": "multi_agent" if multi_result else "workflow",
            "agent_status": (multi_result or {}).get("agent_status", "not_requested"),
            "multi_agent": multi_result,
            "trace": current.get("trace", []),
            "avoid": request.avoid,
            "with_children": request.with_children,
            "diet": request.diet,
            "costs_are_estimates": True,
            "demo": demo,
            "provider": (current.get("provider_info") or {}).get(
                "name", "offline" if demo else "gemini"
            ),
            "remaining_calls": remaining_calls,
        })
    except (ModelCallLimitReached, UserModelCallLimitReached):
        logger.warning("Planning quota reached")
        yield _event("error", {
            "code": "quota_reached",
            "message": "Daily planning limit reached. Please try again tomorrow.",
            "retryable": False,
        })
    except IndexMissingError:
        logger.error("Guide index is missing on the server")
        yield _event("error", {
            "code": "index_missing",
            "message": "The travel guide index is not available. Please try again later.",
            "retryable": False,
        })
    except ModelUnavailableError as exc:
        logger.warning("Planning model failed: %s", exc.diagnostic or str(exc))
        yield _event("error", {
            "code": "model_unavailable",
            "message": "The planning model is temporarily unavailable. Please retry.",
            "retryable": True,
        })
    except Exception:
        logger.exception("Planning stream failed unexpectedly")
        yield _event("error", {
            "code": "plan_failed",
            "message": "Planning failed. Please retry.",
            "retryable": True,
        })


def _stream_updates(updates, current: dict, previous: float) -> Iterator[str]:
    for update in updates:
        for node_name, node_update in update.items():
            current.update(node_update)
            now = time.perf_counter()
            step_name = "draft" if node_name == "draft_itinerary" else node_name
            message = _STEP_MESSAGES.get(node_name)
            if message:
                yield _event("step", {
                    "name": step_name,
                    "message": message,
                    "elapsed_seconds": round(now - previous, 3),
                })
            previous = now


@app.post("/plan")
def plan(request: dict, authorization: str | None = Header(default=None)):
    """Stream planning progress and the final checked itinerary as SSE."""
    try:
        validated_request = TripRequest.model_validate(request)
    except ValidationError as exc:
        unsupported_destination = any(
            error.get("loc") == ("destination",)
            and error.get("type") == "literal_error"
            for error in exc.errors()
        )
        if unsupported_destination:
            available = ", ".join(CITY_COORDS)
            return StreamingResponse(
                iter([_event(
                    "error",
                    {
                        "code": "destination_unavailable",
                        "message": f"That destination isn't available yet. Available now: {available}.",
                        "retryable": False,
                    },
                )]),
                media_type="text/event-stream",
            )
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    demo = demo_mode_enabled()
    remaining_calls = None
    user_id = None
    if not demo:
        user = current_user(authorization)
        user_id = user["id"]
        if limit_reached():
            raise HTTPException(
                status_code=429,
                detail="Daily model call limit reached. Try again tomorrow.",
            )
        try:
            remaining_calls = record_user_model_call(user["id"])
        except UserModelCallLimitReached as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
    live = model_key_configured() and not demo
    requested_mode = request.get("mode") if isinstance(request, dict) else None
    wants_multi = requested_mode in {"multi_agent", "agent"}
    planning_mode = "workflow"
    multi_notice = None
    if wants_multi:
        if user_id is None or not live:
            multi_notice = "Team review is not available for this plan, so standard planning was used."
        else:
            try:
                reserve_user_multi_run(user_id)
            except UserModelCallLimitReached:
                multi_notice = "Daily team review limit reached, so standard planning was used."
            else:
                planning_mode = "multi_agent"
    critic_flag = bool(request.get("critic")) if isinstance(request, dict) else False
    return StreamingResponse(
        _planning_event_stream(
            validated_request,
            demo=demo,
            remaining_calls=remaining_calls,
            critic_flag=critic_flag,
            user_id=user_id,
            live=live,
            planning_mode=planning_mode,
            multi_notice=multi_notice,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _is_api_path(path: str) -> bool:
    path = path.strip("/")
    return (
        path in {"health", "options", "plan", "auth", "trips"}
        or path.startswith(("plan/", "auth/", "trips/"))
    )


@app.api_route("/{frontend_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def serve_frontend(frontend_path: str):
    """Serve built frontend assets and let the client router handle page paths."""
    if _is_api_path(frontend_path):
        raise HTTPException(status_code=404, detail="Not found")

    root = FRONTEND_DIST.resolve()
    candidate = (root / frontend_path).resolve() if frontend_path else root / "index.html"
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Not found") from exc

    if candidate.is_file():
        return FileResponse(candidate)
    index = root / "index.html"
    if index.is_file():
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="Frontend build not found")
