"""Evaluate complete trip plans in offline or live mode."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.checks import trip_cost_breakdown
from backend.app.fake_model import create_fake_model
from backend.app.graph.build import planning_graph
from backend.app.graph import nodes
from backend.app.quota import MAX_MODEL_CALLS_PER_DAY, ModelCallLimitReached, get_model_call_count

TRIPS_PATH = PROJECT_ROOT / "eval" / "trips.json"
RESULTS_DIR = PROJECT_ROOT / "eval"
REQUIRED_CHECKS = ("budget", "logistics", "sources", "avoid")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate complete trip plans.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use the deterministic sample model (default).")
    mode.add_argument("--live", action="store_true", help="Use the configured model provider and daily quota.")
    parser.add_argument("--no-retrieval", action="store_true", help="Run without retrieved guide passages.")
    return parser


def _resolve_trip(spec: dict[str, Any], today=None) -> dict[str, Any]:
    request = {key: value for key, value in spec.items() if key not in {"id", "start_date_offset_days"}}
    offset = spec.get("start_date_offset_days")
    request["start_date"] = (
        ((today or datetime.now(timezone.utc).date()) + timedelta(days=int(offset))).isoformat()
        if offset is not None else None
    )
    return request


def summarize(results: list[dict[str, Any]]) -> dict[str, float | int]:
    count = len(results)
    first_pass = sum(row["all_checks_passed"] and row["revisions"] == 0 for row in results)
    after_revision = sum(row["all_checks_passed"] and row["revisions"] > 0 for row in results)
    stop_count = sum(sum(row["stops_per_day"]) for row in results)
    unverified = sum(row["unverified_stops"] for row in results)
    return {
        "trips": count,
        "first_draft_pass_rate": first_pass / count if count else 0.0,
        "pass_after_revision_rate": after_revision / count if count else 0.0,
        "mean_revisions": sum(row["revisions"] for row in results) / count if count else 0.0,
        "unverified_stop_rate": unverified / stop_count if stop_count else 0.0,
        "empty_days": sum(sum(stops == 0 for stops in row["stops_per_day"]) for row in results),
        "mean_seconds": sum(row["seconds"] for row in results) / count if count else 0.0,
    }


def _plan_one(spec: dict[str, Any], offline: bool, no_retrieval: bool) -> tuple[dict[str, Any], float]:
    request = _resolve_trip(spec)
    initial_state = {
        "user_input": {"raw": f"{request['days']} days in {request['destination']}"},
        "request": request,
        "passages": [],
        "live_data": {},
        "draft": None,
        "feedback": [],
        "revisions": 0,
        "checks": [],
        "unresolved": [],
        "fake_model": create_fake_model(request) if offline else None,
    }

    patches = []
    if offline:
        patches.extend([
            patch.object(nodes, "get_weather", return_value={
                "available": False, "reason": "Weather disabled in offline evaluation.", "days": []
            }),
            patch.object(nodes, "geocode", return_value=None),
        ])
    if no_retrieval:
        patches.extend([
            patch.object(nodes, "INDEX_DIR", Path(tempfile.gettempdir())),
            patch.object(nodes, "retrieve", return_value=[]),
            patch.object(nodes, "retrieve_activity_passages", return_value=[]),
        ])

    started = time.perf_counter()
    try:
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            result = planning_graph.invoke(initial_state)
    except ModelCallLimitReached:
        raise
    finally:
        elapsed = time.perf_counter() - started
    return result, elapsed


def _record(spec: dict[str, Any], state: dict[str, Any], seconds: float, calls: int) -> dict[str, Any]:
    checks = {item["name"]: bool(item["passed"]) for item in state.get("checks", [])}
    for name in REQUIRED_CHECKS:
        checks.setdefault(name, False)
    all_passed = all(checks[name] for name in REQUIRED_CHECKS)
    draft = state.get("draft") or {}
    days = draft.get("days") or []
    stops = [stop for day in days for stop in day.get("stops", [])]
    request = state.get("request") or _resolve_trip(spec)
    costs = (state.get("live_data") or {}).get("costs") or {}
    breakdown = trip_cost_breakdown(draft, request, costs)
    return {
        "id": spec["id"],
        "destination": request.get("destination"),
        "checks": checks,
        "all_checks_passed": all_passed,
        "revisions": int(state.get("revisions", 0)),
        "unresolved": state.get("unresolved", []),
        "unverified_stops": sum(bool(stop.get("unverified")) for stop in stops),
        "stops_per_day": [len(day.get("stops", [])) for day in days],
        "estimate_inr": breakdown["estimate_inr"],
        "budget_inr": request.get("budget"),
        "seconds": round(seconds, 4),
        "real_model_calls": calls,
    }


def _read_existing(path: Path, mode: str, no_retrieval: bool) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("mode") == mode and data.get("no_retrieval") == no_retrieval:
            return data.get("results", [])
    except (OSError, ValueError, AttributeError):
        return []
    return []


def _save(path: Path, mode: str, no_retrieval: bool, results: list[dict[str, Any]], stopped: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "mode": mode,
        "no_retrieval": no_retrieval,
        "complete": not stopped,
        "stopped_at_daily_cap": stopped,
        "summary": summarize(results),
        "results": results,
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def evaluate(
    trips: list[dict[str, Any]],
    mode: str,
    no_retrieval: bool,
    output_path: Path,
    planner: Callable[[dict[str, Any], bool, bool], tuple[dict[str, Any], float]] = _plan_one,
    quota_count: Callable[[], int] = get_model_call_count,
) -> tuple[list[dict[str, Any]], bool]:
    results = _read_existing(output_path, mode, no_retrieval)
    completed = {row["id"] for row in results}
    stopped_at_cap = False
    for trip in trips:
        if trip["id"] in completed:
            continue
        if mode == "live" and quota_count() >= MAX_MODEL_CALLS_PER_DAY:
            stopped_at_cap = True
            break
        before = quota_count() if mode == "live" else 0
        try:
            state, seconds = planner(trip, mode == "offline", no_retrieval)
        except ModelCallLimitReached:
            stopped_at_cap = True
            break
        after = quota_count() if mode == "live" else 0
        results.append(_record(trip, state, seconds, after - before))
        completed.add(trip["id"])
        _save(output_path, mode, no_retrieval, results, stopped=False)
    if len(completed) < len(trips):
        stopped_at_cap = stopped_at_cap or mode == "live"
    _save(output_path, mode, no_retrieval, results, stopped_at_cap)
    return results, stopped_at_cap


def _print_report(results: list[dict[str, Any]], stopped: bool) -> None:
    print("| Trip | Checks (budget/logistics/sources/avoid) | Revisions | Unresolved | Unverified | Stops/day | Estimate / budget (INR) | Seconds | Calls |")
    print("|---|---|---:|---|---:|---|---:|---:|---:|")
    for row in results:
        checks = "/".join("PASS" if row["checks"][name] else "FAIL" for name in REQUIRED_CHECKS)
        unresolved = "; ".join(row["unresolved"]) or "-"
        estimate = "unknown" if row["estimate_inr"] is None else f"{row['estimate_inr']:.0f}"
        print(f"| {row['id']} | {checks} | {row['revisions']} | {unresolved} | {row['unverified_stops']} | {','.join(map(str, row['stops_per_day']))} | {estimate} / {row['budget_inr']:.0f} | {row['seconds']:.2f} | {row['real_model_calls']} |")
    summary = summarize(results)
    print("\nSummary")
    print(f"First-draft all-check pass rate: {summary['first_draft_pass_rate']:.1%}")
    print(f"All-check pass after revision: {summary['pass_after_revision_rate']:.1%}")
    print(f"Mean revisions: {summary['mean_revisions']:.2f}")
    print(f"Unverified stop rate: {summary['unverified_stop_rate']:.1%}")
    print(f"Empty days: {summary['empty_days']}")
    print(f"Mean seconds: {summary['mean_seconds']:.2f}")
    if stopped:
        print(f"Stopped at the daily cap ({MAX_MODEL_CALLS_PER_DAY}); rerun later to resume remaining trips.")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    mode = "live" if args.live else "offline"
    suffix = f"_{mode}" + ("_no_retrieval" if args.no_retrieval else "") + ".json"
    output_path = RESULTS_DIR / f"results{suffix}"
    trips = json.loads(TRIPS_PATH.read_text(encoding="utf-8"))
    if args.live:
        print("Live evaluation uses the configured model provider and daily quota.")
    results, stopped = evaluate(trips, mode, args.no_retrieval, output_path)
    print(f"Results saved to {output_path.relative_to(PROJECT_ROOT)}")
    _print_report(results, stopped)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
