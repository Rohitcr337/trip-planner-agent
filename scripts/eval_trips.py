"""Evaluate complete trip plans in offline or live mode."""
from __future__ import annotations

import argparse
import json
import re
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
from backend.app.quota import (
    ModelCallLimitReached,
    get_max_model_calls_per_day,
    get_model_call_count,
)

TRIPS_PATH = PROJECT_ROOT / "eval" / "trips.json"
RESULTS_DIR = PROJECT_ROOT / "eval"
REQUIRED_CHECKS = ("budget", "logistics", "sources", "avoid", "grounding", "candidate_selection")
CALLS_PER_TRIP_ESTIMATE = 3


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


def _status(row: dict[str, Any]) -> str:
    if row.get("status") in {"planned", "checks_failed", "no_draft"}:
        return row["status"]
    if not row.get("stops_per_day"):
        return "no_draft"
    return "planned" if row.get("all_checks_passed") else "checks_failed"


def summarize(results: list[dict[str, Any]]) -> dict[str, float | int]:
    count = len(results)
    drafted = [row for row in results if _status(row) != "no_draft"]
    drafted_count = len(drafted)
    no_draft = count - drafted_count
    first_pass = sum(row["all_checks_passed"] and row["revisions"] == 0 for row in drafted)
    after_revision = sum(row["all_checks_passed"] and row["revisions"] > 0 for row in drafted)
    stop_count = sum(sum(row["stops_per_day"]) for row in drafted)
    unverified = sum(row["unverified_stops"] for row in drafted)
    unsupported = sum(
        row.get("unsupported_stops", row["unverified_stops"]) for row in drafted
    )
    candidate_stops = sum(row.get("candidate_stops", 0) for row in drafted)
    duplicate_stops = sum(row.get("duplicate_stops", 0) for row in drafted)
    stops_without_kind = sum(row.get("stops_without_kind", 0) for row in drafted)
    return {
        "trips": count,
        "drafted_trips": drafted_count,
        "trips_without_draft": no_draft,
        "first_draft_pass_rate": first_pass / drafted_count if drafted_count else 0.0,
        "pass_after_revision_rate": after_revision / drafted_count if drafted_count else 0.0,
        "mean_revisions": sum(row["revisions"] for row in drafted) / drafted_count if drafted_count else 0.0,
        "unverified_stop_rate": unverified / stop_count if stop_count else 0.0,
        "unsupported_stop_rate": unsupported / stop_count if stop_count else 0.0,
        "candidate_stop_rate": candidate_stops / stop_count if stop_count else 0.0,
        "duplicate_stops": duplicate_stops,
        "mean_duplicate_stops_per_plan": duplicate_stops / drafted_count if drafted_count else 0.0,
        "stops_without_kind": stops_without_kind,
        "stop_kind_missing_rate": stops_without_kind / stop_count if stop_count else 0.0,
        "empty_days": sum(sum(stops == 0 for stops in row["stops_per_day"]) for row in drafted),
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
        "candidates": [],
        "candidate_issues": [],
        "candidate_issue_revision_done": False,
        "interest_passage_count": 0,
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
        checks.setdefault(name, name == "candidate_selection")
    draft_value = state.get("draft")
    has_draft = draft_value is not None
    all_passed = has_draft and all(checks[name] for name in REQUIRED_CHECKS)
    draft = draft_value or {}
    days = draft.get("days") or []
    stops = [stop for day in days for stop in day.get("stops", [])]
    names = [
        re.sub(r"[^a-z0-9]+", " ", str(stop.get("name", "")).casefold()).strip()
        for stop in stops
    ]
    seen_names: set[str] = set()
    duplicate_count = 0
    for name in names:
        if name and name in seen_names:
            duplicate_count += 1
        elif name:
            seen_names.add(name)
    request = state.get("request") or _resolve_trip(spec)
    costs = (state.get("live_data") or {}).get("costs") or {}
    breakdown = trip_cost_breakdown(draft, request, costs)
    return {
        "id": spec["id"],
        "destination": request.get("destination"),
        "checks": checks,
        "all_checks_passed": all_passed,
        "status": "no_draft" if not has_draft else "planned" if all_passed else "checks_failed",
        "cause": (state.get("draft_error") or "no draft was produced") if not has_draft else None,
        "revisions": int(state.get("revisions", 0)),
        "unresolved": state.get("unresolved", []),
        "unverified_stops": sum(bool(stop.get("unverified")) for stop in stops),
        "unsupported_stops": sum(bool(stop.get("unverified")) for stop in stops),
        "unsupported_stop_rate": sum(bool(stop.get("unverified")) for stop in stops) / len(stops) if stops else 0.0,
        "candidate_stops": sum(stop.get("candidate_id") is not None for stop in stops),
        "candidate_stop_rate": sum(stop.get("candidate_id") is not None for stop in stops) / len(stops) if stops else 0.0,
        "duplicate_stops": duplicate_count,
        "stops_without_kind": sum(not stop.get("kind") for stop in stops),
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
            return [
                row for row in data.get("results", [])
                if _status(row) == "no_draft"
                or (
                    all(name in row.get("checks", {}) for name in REQUIRED_CHECKS)
                    and "unsupported_stop_rate" in row
                    and "candidate_stop_rate" in row
                    and "duplicate_stops" in row
                    and "stops_without_kind" in row
                )
            ]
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


def _partial_path(path: Path) -> Path:
    return path.with_name(f"{path.stem}_partial{path.suffix}")


def _merge_results(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for group in groups:
        for row in group:
            rows[row["id"]] = row
    return list(rows.values())


def evaluate(
    trips: list[dict[str, Any]],
    mode: str,
    no_retrieval: bool,
    output_path: Path,
    planner: Callable[[dict[str, Any], bool, bool], tuple[dict[str, Any], float]] = _plan_one,
    quota_count: Callable[[], int] = get_model_call_count,
) -> tuple[list[dict[str, Any]], bool]:
    partial_path = _partial_path(output_path) if mode == "live" else output_path
    results = (
        _merge_results(
            _read_existing(output_path, mode, no_retrieval),
            _read_existing(partial_path, mode, no_retrieval),
        )
        if partial_path != output_path
        else _read_existing(output_path, mode, no_retrieval)
    )
    completed = {row["id"] for row in results if _status(row) != "no_draft"}
    stopped_at_cap = False
    call_cap = get_max_model_calls_per_day() if mode == "live" else 0
    for trip in trips:
        if trip["id"] in completed:
            continue
        if mode == "live" and call_cap - quota_count() < CALLS_PER_TRIP_ESTIMATE:
            stopped_at_cap = True
            break
        before = quota_count() if mode == "live" else 0
        try:
            state, seconds = planner(trip, mode == "offline", no_retrieval)
        except ModelCallLimitReached:
            stopped_at_cap = True
            break
        after = quota_count() if mode == "live" else 0
        row = _record(trip, state, seconds, after - before)
        results = _merge_results(results, [row])
        if _status(row) != "no_draft":
            completed.add(trip["id"])
        _save(partial_path, mode, no_retrieval, results, stopped=False)
    attempted = {row["id"] for row in results}
    if any(trip["id"] not in attempted for trip in trips):
        stopped_at_cap = stopped_at_cap or mode == "live"
    all_trips_drafted = (
        len(completed) == len(trips)
        and all(_status(row) != "no_draft" for row in results)
    )
    final_path = output_path if mode != "live" or all_trips_drafted else partial_path
    _save(final_path, mode, no_retrieval, results, stopped_at_cap)
    return results, stopped_at_cap


def _print_report(
    results: list[dict[str, Any]], stopped: bool, *, mode: str = "offline",
    total_trips: int | None = None,
) -> None:
    total = total_trips if total_trips is not None else len(results)
    no_draft = sum(_status(row) == "no_draft" for row in results)
    print(f"Trips without a draft: {no_draft} of {total}")
    print("| Trip | Status / cause | Checks | Revisions | Unresolved | Unverified | Unsupported rate | Candidate rate | Duplicates | No kind | Stops/day | Estimate / budget (INR) | Seconds | Calls |")
    print("|---|---|---|---:|---|---:|---:|---:|---:|---:|---|---:|---:|---:|")
    for row in results:
        checks = "/".join("PASS" if row.get("checks", {}).get(name, False) else "FAIL" for name in REQUIRED_CHECKS)
        unresolved = "; ".join(row["unresolved"]) or "-"
        status = _status(row)
        cause = row.get("cause") or ("previous run did not save a draft" if status == "no_draft" else None)
        status_text = f"{status}: {cause}" if cause else status
        estimate = "unknown" if row["estimate_inr"] is None else f"{row['estimate_inr']:.0f}"
        budget = "unknown" if row["budget_inr"] is None else f"{row['budget_inr']:.0f}"
        stop_count = sum(row.get("stops_per_day", []))
        unsupported_rate = row.get(
            "unsupported_stop_rate",
            row.get("unverified_stops", 0) / stop_count if stop_count else 0.0,
        )
        print(f"| {row['id']} | {status_text} | {checks} | {row['revisions']} | {unresolved} | {row['unverified_stops']} | {unsupported_rate:.1%} | {row.get('candidate_stop_rate', 0.0):.1%} | {row.get('duplicate_stops', 0)} | {row.get('stops_without_kind', 0)} | {','.join(map(str, row['stops_per_day']))} | {estimate} / {budget} | {row['seconds']:.2f} | {row['real_model_calls']} |")
    summary = summarize(results)
    print("\nSummary")
    print(f"Trips without a draft: {no_draft} of {total}")
    print(f"Pass rates use drafted trips only: {summary['drafted_trips']} of {total}")
    print(f"First-draft all-check pass rate: {summary['first_draft_pass_rate']:.1%}")
    print(f"All-check pass after revision: {summary['pass_after_revision_rate']:.1%}")
    print(f"Mean revisions: {summary['mean_revisions']:.2f}")
    print(f"Unverified stop rate: {summary['unverified_stop_rate']:.1%}")
    print(f"Unsupported stop rate: {summary['unsupported_stop_rate']:.1%}")
    print(f"Stops from named candidates: {summary['candidate_stop_rate']:.1%}")
    print(f"Duplicate stops: {summary['duplicate_stops']} ({summary['mean_duplicate_stops_per_plan']:.2f} per plan)")
    print(f"Stops without kind: {summary['stops_without_kind']} ({summary['stop_kind_missing_rate']:.1%})")
    print(f"Empty days: {summary['empty_days']}")
    print(f"Mean seconds: {summary['mean_seconds']:.2f}")
    if mode == "live" and no_draft > total / 2:
        print("Evaluation not meaningful: the model was unavailable")
    if stopped:
        print(f"Stopped before the remaining daily call allowance fell below {CALLS_PER_TRIP_ESTIMATE}; rerun later to resume remaining trips.")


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
    final_path = output_path if mode != "live" or all(_status(row) != "no_draft" for row in results) and len({row['id'] for row in results if _status(row) != 'no_draft'}) == len(trips) else _partial_path(output_path)
    print(f"Results saved to {final_path.relative_to(PROJECT_ROOT)}")
    _print_report(results, stopped, mode=mode, total_trips=len(trips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
