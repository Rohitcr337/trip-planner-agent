"""Run the trip planning graph from a terminal."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.critic import CRITIC_SETTINGS, DEFAULT_PLANNER_CRITIC
from backend.app.graph import nodes
from backend.app.graph.build import planning_graph
from backend.app.graph.state import TripState
from backend.app.fake_model import create_fake_model
from backend.app.llm import ask as real_ask
from backend.app.schemas import TripRequest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Plan a city trip.")
    parser.add_argument("--planner", choices=("rules", "llm"), default="rules")
    parser.add_argument("--city", required=True, choices=("Jaipur", "Chennai", "Goa"))
    parser.add_argument("--days", required=True, type=int)
    parser.add_argument("--budget", required=True, type=float, help="Total trip budget per person in INR")
    parser.add_argument("--interests", required=True, help="Comma-separated interests")
    parser.add_argument("--style", choices=("relaxed", "packed"), default="relaxed")
    parser.add_argument("--start-date", help="Optional start date (YYYY-MM-DD)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", dest="offline", action="store_true", help="Use the deterministic local model (default)")
    mode.add_argument("--live", dest="offline", action="store_false", help="Use the real model and spend model quota")
    parser.set_defaults(offline=True)
    parser.add_argument("--no-weather", action="store_true", help="Skip the optional weather lookup")
    parser.add_argument("--debug-save", action="store_true", help="Save raw model text when a response cannot be parsed")
    parser.add_argument("--no-cache", action="store_true", help="Do not read or write model response cache")
    parser.add_argument(
        "--critic", choices=CRITIC_SETTINGS, default=DEFAULT_PLANNER_CRITIC,
        help="Optional critic round after the hard checks (off, rules or llm).",
    )
    return parser


def _print_critic(
    review: dict[str, Any] | None, output: Callable[..., Any] = print
) -> None:
    """Print a one-line critic summary without prompts, keys or user text."""
    if not isinstance(review, dict):
        return
    setting = review.get("setting") or DEFAULT_PLANNER_CRITIC
    if review.get("skipped"):
        output(f"Critic {setting}: skipped ({review['skipped']})")
        return
    if setting == DEFAULT_PLANNER_CRITIC:
        output("Critic: off")
        return
    applied = len(review.get("applied") or [])
    rejected = len(review.get("rejected") or [])
    issues = len(review.get("issues") or [])
    output(f"Critic {setting}: {issues} issues, {applied} swaps applied, {rejected} rejected")


def _print_result(
    state: dict[str, Any], elapsed: float, real_model_calls: int,
    output: Callable[..., Any] = print,
    debug_save: bool = False,
) -> None:
    draft = state.get("draft")
    if draft:
        provider = state.get("provider_info") or {}
        if provider:
            output(f"Provider: {provider.get('name', 'unknown')} {provider.get('model', '')}".rstrip())
        for day in draft.get("days", []):
            date_text = f" ({day['date']})" if day.get("date") else ""
            output(f"Day {day.get('day')}{date_text}")
            if not day.get("stops"):
                output("  No stops found in retrieved passages.")
            for stop in day.get("stops", []):
                output(
                    f"  {stop.get('time_slot', 'time unknown')}: {stop.get('name', 'Unnamed stop')} "
                    f"— {stop.get('area', 'area unknown')} — INR {float(stop.get('est_cost_inr') or 0):.0f} estimated"
                )
                if stop.get("kind"):
                    output(f"    Kind: {stop['kind']}")
                if stop.get("excerpt"):
                    output(f"    Excerpt: {stop['excerpt']}")
                sources = stop.get("sources") or []
                for source in sources:
                    output(f"    Source: {source.get('source_name')} — {source.get('source_url')}")
                if stop.get("unverified"):
                    output("    UNVERIFIED")
    else:
        output("No itinerary was produced.")
        output(f"Why: {state.get('draft_error') or 'The planning graph ended without a draft.'}")
        raw_response = state.get("debug_raw_response")
        if debug_save and isinstance(raw_response, str):
            debug_dir = PROJECT_ROOT / "cache" / "debug"
            debug_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            debug_path = debug_dir / f"{timestamp}.txt"
            debug_path.write_text(raw_response, encoding="utf-8")
            output(debug_path.relative_to(PROJECT_ROOT).as_posix())
    output("Costs are estimates.")
    for check in state.get("checks", []):
        label = "PASS" if check.get("passed") else "FAIL"
        output(f"{label} {check.get('name')}: {check.get('reason')}")
    _print_critic(state.get("critic_review"), output)
    output(f"Revisions: {state.get('revisions', 0)}")
    output(f"Real model calls: {real_model_calls}")
    unresolved = state.get("unresolved") or []
    output("Unresolved issues:")
    if unresolved:
        for reason in unresolved:
            output(f"  - {reason}")
    else:
        output("  None")
    output(f"Elapsed time: {elapsed:.2f} seconds")


def run_trip(
    args: argparse.Namespace,
    model_call: Callable[[str], str] | None = None,
    output: Callable[..., Any] = print,
) -> dict[str, Any]:
    request = {
        "destination": args.city,
        "days": args.days,
        "budget": args.budget,
        "interests": [item.strip() for item in args.interests.split(",") if item.strip()],
        "style": args.style,
        "start_date": args.start_date,
    }
    if not request["interests"]:
        raise ValueError("--interests must contain at least one item")
    request = TripRequest.model_validate(request).model_dump(mode="json")

    original_weather = nodes.get_weather
    original_ask = nodes.ask
    real_model_calls = 0
    fake_model = create_fake_model(request)

    def counted_model(prompt: str, **ask_options: Any) -> str:
        nonlocal real_model_calls
        real_model_calls += 1
        if model_call is not None:
            return model_call(prompt)
        return real_ask(prompt, **ask_options)

    if not args.offline:
        nodes.ask = counted_model
    if args.no_weather:
        nodes.get_weather = lambda city, start_date, days: {
            "available": False, "reason": "Weather lookup disabled by --no-weather.", "days": []
        }
    started = time.perf_counter()
    try:
        if not args.offline:
            output("Warning: live mode calls the real model and spends model quota.")
        initial_state: TripState = {
            "user_input": {"raw": f"{args.days} days in {args.city}; interests: {', '.join(request['interests'])}"},
            "request": request,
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
            "fake_model": fake_model if args.offline else None,
            "debug_save": bool(getattr(args, "debug_save", False)),
            "no_cache": bool(getattr(args, "no_cache", False)),
            "critic_setting": getattr(args, "critic", DEFAULT_PLANNER_CRITIC),
        }
        result = planning_graph.invoke(initial_state)
    finally:
        nodes.get_weather = original_weather
        nodes.ask = original_ask
    elapsed = time.perf_counter() - started
    _print_result(result, elapsed, real_model_calls, output, bool(getattr(args, "debug_save", False)))
    if getattr(args, "debug_save", False):
        debug_dir = PROJECT_ROOT / "cache" / "debug"
        debug_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        candidate_path = debug_dir / f"{timestamp}_candidates.json"
        candidate_path.write_text(
            json.dumps(result.get("candidates") or [], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        output(candidate_path.relative_to(PROJECT_ROOT).as_posix())
    return result


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.planner == "llm" and args.offline:
            parser.error("--planner llm requires --live")
        if args.planner == "rules" and not args.offline:
            parser.error("--live requires --planner llm")
        if args.days < 1 or args.days > 7:
            parser.error("--days must be between 1 and 7")
        if args.budget <= 0:
            parser.error("--budget must be greater than 0")
        if args.start_date:
            date.fromisoformat(args.start_date)
        run_trip(args)
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
