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
from backend.app.candidate_rules import trip_interest_coverage
from backend.app.fake_model import create_fake_model
from backend.app.graph.build import planning_graph
from backend.app.graph import nodes
from backend.app import llm
from backend.app.quota import (
    ModelCallLimitReached,
    get_daily_token_budget,
    get_max_model_calls_per_day,
    get_model_call_count,
)

TRIPS_PATH = PROJECT_ROOT / "eval" / "trips.json"
RESULTS_DIR = PROJECT_ROOT / "eval"
REQUIRED_CHECKS = ("budget", "logistics", "sources", "avoid", "grounding", "candidate_selection")
CALLS_PER_TRIP_ESTIMATE = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate complete trip plans.")
    parser.add_argument("--planner", choices=("rules", "llm"), default="rules")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use the deterministic sample model (default).")
    mode.add_argument("--live", action="store_true", help="Use the configured model provider and daily quota.")
    parser.add_argument("--no-retrieval", action="store_true", help="Run without retrieved guide passages.")
    parser.add_argument("--max-trips", type=int, default=None, metavar="N", help="Evaluate at most N trips.")
    parser.add_argument("--only", default=None, metavar="IDS", help="Comma-separated trip ids to evaluate.")
    parser.add_argument(
        "--pause-seconds", type=float, default=0.0, metavar="S",
        help="Pause S seconds between trips (never after the last).",
    )
    parser.add_argument(
        "--resume", action=argparse.BooleanOptionalAction, default=True,
        help="Skip trips that already have a draft in the saved results (default: on).",
    )
    return parser


def select_trips(
    trips: list[dict[str, Any]], only: str | None, max_trips: int | None
) -> list[dict[str, Any]]:
    """Keep the requested trip ids, in dataset order, then cap the count."""
    selected = trips
    if only:
        wanted = {item.strip() for item in only.split(",") if item.strip()}
        selected = [trip for trip in selected if trip["id"] in wanted]
    if max_trips is not None:
        selected = selected[:max_trips]
    return selected


def _resolve_trip(spec: dict[str, Any], today=None) -> dict[str, Any]:
    request = {key: value for key, value in spec.items() if key not in {"id", "start_date_offset_days"}}
    offset = spec.get("start_date_offset_days")
    request["start_date"] = (
        ((today or datetime.now(timezone.utc).date()) + timedelta(days=int(offset))).isoformat()
        if offset is not None else None
    )
    return request


def _status(row: dict[str, Any]) -> str:
    if row.get("status") in {"planned", "checks_failed", "no_draft", "model_failure", "error", "infeasible_budget"}:
        return row["status"]
    if not row.get("stops_per_day"):
        return "no_draft"
    return "planned" if row.get("all_checks_passed") else "checks_failed"


def _distinct_areas_per_day(days: list[dict[str, Any]], destination: Any) -> list[int]:
    city = str(destination or "").casefold()
    return [
        len({
            area for stop in day.get("stops", [])
            if (area := str(stop.get("area") or "").casefold()) and area != city
        })
        for day in days
    ]


def _drafted(row: dict[str, Any]) -> bool:
    return row.get("plan") is not None or _status(row) in {"planned", "checks_failed"}


def summarize(results: list[dict[str, Any]]) -> dict[str, float | int]:
    count = len(results)
    drafted = [row for row in results if _drafted(row)]
    drafted_count = len(drafted)
    infeasible_budget = sum(_status(row) == "infeasible_budget" for row in results)
    no_draft = count - drafted_count - infeasible_budget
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
    stop_areas = [
        area_count for row in drafted for area_count in row.get("distinct_areas_per_day", [])
    ]
    budget_ratios = [row["estimate_budget_ratio"] for row in drafted if row.get("estimate_budget_ratio") is not None]
    total_prompt_tokens = sum(row.get("prompt_tokens", 0) for row in results)
    total_completion_tokens = sum(row.get("completion_tokens", 0) for row in results)
    total_tokens = total_prompt_tokens + total_completion_tokens
    return {
        "trips": count,
        "drafted_trips": drafted_count,
        "trips_without_draft": no_draft,
        "infeasible_budget": infeasible_budget,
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
        "checks_passed_rate": sum(row.get("checks_passed_rate", 0.0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "all_checks_passed_rate": sum(bool(row.get("all_checks_passed")) for row in drafted) / drafted_count if drafted_count else 0.0,
        "interest_coverage": sum(row.get("interest_coverage", 0.0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "mean_distinct_areas_per_day": sum(stop_areas) / len(stop_areas) if stop_areas else 0.0,
        "mean_estimate_budget_ratio": sum(budget_ratios) / len(budget_ratios) if budget_ratios else 0.0,
        "budget_pass_rate": sum(bool(row.get("checks", {}).get("budget")) for row in drafted) / drafted_count if drafted_count else 0.0,
        "mean_real_model_calls": sum(row.get("real_model_calls", 0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_tokens": total_tokens,
        "mean_tokens_per_drafted_trip": total_tokens / drafted_count if drafted_count else 0.0,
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
    except Exception as exc:
        result = dict(initial_state)
        result["draft_error"] = str(exc)
        result["draft_failure_type"] = "error"
        return result, time.perf_counter() - started
    return result, time.perf_counter() - started


def _record(
    spec: dict[str, Any], state: dict[str, Any], seconds: float, calls: int,
    planner_name: str | None = None, tokens: dict[str, int] | None = None,
) -> dict[str, Any]:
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
    distinct_areas_per_day = _distinct_areas_per_day(days, request.get("destination"))
    budget = request.get("budget")
    estimate = breakdown["estimate_inr"]
    infeasible = state.get("budget_infeasible") or {}
    failure_type = state.get("draft_failure_type")
    prompt_tokens = int((tokens or {}).get("prompt_tokens", 0))
    completion_tokens = int((tokens or {}).get("completion_tokens", 0))
    if not has_draft and infeasible:
        status = "infeasible_budget"
    elif failure_type == "provider":
        status = "model_failure"
    elif failure_type == "error":
        status = "error"
    elif not has_draft:
        status = "no_draft"
    else:
        status = "planned" if all_passed else "checks_failed"
    return {
        "id": spec["id"],
        "planner": planner_name or ("rules" if state.get("fake_model") is not None else "llm"),
        "destination": request.get("destination"),
        "request": {
            key: request.get(key)
            for key in ("destination", "days", "budget", "interests", "style", "start_date")
        },
        "plan": draft if has_draft else None,
        "checks": checks,
        "checks_passed": sum(bool(value) for value in checks.values()),
        "checks_total": len(checks),
        "checks_passed_rate": sum(bool(value) for value in checks.values()) / len(checks) if checks else 0.0,
        "all_checks_passed": all_passed,
        "status": status,
        "cause": (state.get("draft_error") or "no draft was produced") if not has_draft else None,
        "minimum_budget_inr": infeasible.get("minimum_budget_inr"),
        "budget_notice": infeasible.get("notice"),
        "revisions": int(state.get("revisions", 0)),
        "unresolved": state.get("unresolved", []),
        "unverified_stops": sum(bool(stop.get("unverified")) for stop in stops),
        "unsupported_stops": sum(bool(stop.get("unverified")) for stop in stops),
        "unsupported_stop_rate": sum(bool(stop.get("unverified")) for stop in stops) / len(stops) if stops else 0.0,
        "candidate_stops": sum(stop.get("candidate_id") is not None for stop in stops),
        "candidate_ids": [stop.get("candidate_id") for stop in stops],
        "candidate_stop_rate": sum(stop.get("candidate_id") is not None for stop in stops) / len(stops) if stops else 0.0,
        "duplicate_stops": duplicate_count,
        "stops_without_kind": sum(not stop.get("kind") for stop in stops),
        "interest_coverage": trip_interest_coverage(request.get("interests", []), stops),
        "distinct_areas_per_day": distinct_areas_per_day,
        "stops_per_day": [len(day.get("stops", [])) for day in days],
        "estimate_inr": estimate,
        "budget_inr": budget,
        "estimate_budget_ratio": estimate / budget if estimate is not None and budget else None,
        "seconds": round(seconds, 4),
        "real_model_calls": calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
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
                    and "interest_coverage" in row
                    and "distinct_areas_per_day" in row
                    and "plan" in row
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
    planner_name: str | None = None,
    *,
    resume: bool = True,
    pause_seconds: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], bool]:
    partial_path = _partial_path(output_path) if mode == "live" else output_path
    if resume:
        results = (
            _merge_results(
                _read_existing(output_path, mode, no_retrieval),
                _read_existing(partial_path, mode, no_retrieval),
            )
            if partial_path != output_path
            else _read_existing(output_path, mode, no_retrieval)
        )
    else:
        results = []
    completed = {row["id"] for row in results if _status(row) != "no_draft"}
    stopped_at_cap = False
    processed_this_run = 0
    call_cap = get_max_model_calls_per_day() if mode == "live" else 0
    for trip in trips:
        if trip["id"] in completed:
            continue
        if mode == "live" and call_cap - quota_count() < CALLS_PER_TRIP_ESTIMATE:
            stopped_at_cap = True
            break
        if processed_this_run > 0 and pause_seconds > 0:
            sleep(pause_seconds)
        processed_this_run += 1
        before = quota_count() if mode == "live" else 0
        before_tokens = llm.total_token_usage()
        try:
            state, seconds = planner(trip, mode == "offline", no_retrieval)
        except ModelCallLimitReached:
            stopped_at_cap = True
            break
        except Exception as exc:
            # Catch unexpected exceptions from the planner, record and continue
            state = {
                "request": _resolve_trip(trip),
                "draft": None,
                "draft_error": str(exc),
                "draft_failure_type": "error",
                "checks": [],
                "revisions": 0,
                "unresolved": [],
            }
            seconds = 0.0
        after = quota_count() if mode == "live" else 0
        after_tokens = llm.total_token_usage()
        tokens = {key: after_tokens[key] - before_tokens[key] for key in before_tokens}
        row = _record(
            trip, state, seconds, after - before,
            planner_name or ("rules" if mode == "offline" else "llm"),
            tokens=tokens,
        )
        results = _merge_results(results, [row])
        if _status(row) not in {"no_draft", "error", "model_failure"}:
            completed.add(trip["id"])
        _save(partial_path, mode, no_retrieval, results, stopped=False)
    attempted = {row["id"] for row in results}
    if any(trip["id"] not in attempted for trip in trips):
        stopped_at_cap = stopped_at_cap or mode == "live"
    all_trips_drafted = (
        len(completed) == len(trips)
        and all(_status(row) not in {"no_draft", "infeasible_budget"} for row in results)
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
    print("| Trip | Planner | Status / cause | Checks | Revisions | Unresolved | Unsupported | Duplicates | No kind | Interest coverage | Areas/day | Estimate / budget (INR) | Seconds | Calls |")
    print("|---|---|---|---|---:|---|---:|---:|---:|---:|---|---:|---:|---:|")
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
        areas = ",".join(map(str, row.get("distinct_areas_per_day", []))) or "-"
        interest = row.get("interest_coverage", 0.0)
        print(f"| {row['id']} | {row.get('planner', mode)} | {status_text} | {checks} | {row['revisions']} | {unresolved} | {unsupported_rate:.1%} | {row.get('duplicate_stops', 0)} | {row.get('stops_without_kind', 0)} | {interest:.1%} | {areas} | {estimate} / {budget} | {row['seconds']:.2f} | {row['real_model_calls']} |")
    summary = summarize(results)
    print("\nSummary")
    print(f"Trips without a draft: {no_draft} of {total}")
    print(f"Infeasible budgets: {summary['infeasible_budget']}")
    print(f"Pass rates use drafted trips only: {summary['drafted_trips']} of {total}")
    print(f"First-draft all-check pass rate: {summary['first_draft_pass_rate']:.1%}")
    print(f"All-check pass after revision: {summary['pass_after_revision_rate']:.1%}")
    print(f"Mean revisions: {summary['mean_revisions']:.2f}")
    print(f"Unverified stop rate: {summary['unverified_stop_rate']:.1%}")
    print(f"Unsupported stop rate: {summary['unsupported_stop_rate']:.1%}")
    print(f"Stops from named candidates: {summary['candidate_stop_rate']:.1%}")
    print(f"Duplicate stops: {summary['duplicate_stops']} ({summary['mean_duplicate_stops_per_plan']:.2f} per plan)")
    print(f"Stops without kind: {summary['stops_without_kind']} ({summary['stop_kind_missing_rate']:.1%})")
    print(f"Interest coverage: {summary['interest_coverage']:.1%}")
    print(f"Mean distinct areas per day: {summary['mean_distinct_areas_per_day']:.2f}")
    print(f"Budget pass rate: {summary['budget_pass_rate']:.1%}")
    print(f"Mean estimate / budget ratio: {summary['mean_estimate_budget_ratio']:.2f}")
    print(f"Empty days: {summary['empty_days']}")
    print(f"Mean seconds: {summary['mean_seconds']:.2f}")
    print(
        f"Total tokens (provider-reported): {summary['total_tokens']} "
        f"({summary['total_prompt_tokens']} prompt, {summary['total_completion_tokens']} completion)"
    )
    print(f"Mean tokens per drafted trip: {summary['mean_tokens_per_drafted_trip']:.0f}")
    if mode == "live":
        budget = get_daily_token_budget()
        per_trip = summary["mean_tokens_per_drafted_trip"]
        if per_trip > 0:
            fits = int(budget // per_trip)
            print(f"Planning estimate: about {per_trip:.0f} tokens per trip; {fits} trips fit in the daily token budget ({budget}).")
        else:
            print(f"Planning estimate: no provider-reported tokens yet; daily token budget {budget}.")
    if mode == "live" and no_draft > total / 2:
        print("Evaluation not meaningful: the model was unavailable")
    if stopped:
        print(f"Stopped before the remaining daily call allowance fell below {CALLS_PER_TRIP_ESTIMATE}; rerun later to resume remaining trips.")


def _comparison_winner(rules_value: float, llm_value: float, direction: str, threshold: float) -> str:
    difference = rules_value - llm_value
    if abs(difference) < threshold:
        return "unclear"
    if direction == "higher":
        return "rules" if difference > 0 else "llm"
    return "rules" if difference < 0 else "llm"


def _print_comparison(rules_rows: list[dict[str, Any]], llm_rows: list[dict[str, Any]]) -> None:
    rules_ids = {row.get("id") for row in rules_rows if _drafted(row)}
    llm_ids = {row.get("id") for row in llm_rows if _drafted(row)}
    shared_ids = rules_ids & llm_ids
    print("\nPlanner comparison")
    if not shared_ids:
        print("No trips were drafted by both planners; comparison skipped.")
        return
    rules_shared = [row for row in rules_rows if row.get("id") in shared_ids]
    llm_shared = [row for row in llm_rows if row.get("id") in shared_ids]

    def normalized(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            dict(
                row,
                distinct_areas_per_day=_distinct_areas_per_day(
                    (row.get("plan") or {}).get("days") or [],
                    row.get("destination") or (row.get("request") or {}).get("destination"),
                ),
            )
            for row in rows
        ]

    rules = summarize(normalized(rules_shared))
    llm = summarize(normalized(llm_shared))
    metrics = [
        ("Checks passed", "checks_passed_rate", "higher", 0.05, "percent"),
        ("Trips passing every check", "all_checks_passed_rate", "higher", 0.05, "percent"),
        ("Unsupported stops", "unsupported_stop_rate", "lower", 0.05, "percent"),
        ("Duplicate stops per plan", "mean_duplicate_stops_per_plan", "lower", 0.1, "number"),
        ("Stops without kind", "stop_kind_missing_rate", "lower", 0.05, "percent"),
        ("Interest coverage", "interest_coverage", "higher", 0.05, "percent"),
        ("Distinct areas per day", "mean_distinct_areas_per_day", "lower", 0.5, "number"),
        ("Budget pass rate", "budget_pass_rate", "higher", 0.05, "percent"),
        ("Seconds per trip", "mean_seconds", "lower", 0.25, "number"),
        ("Real calls per trip", "mean_real_model_calls", "lower", 0.25, "number"),
    ]
    print(f"Shared drafted trips: {len(shared_ids)}")
    print("| Metric | rules | llm | Clearly better |")
    print("|---|---:|---:|---|")
    for label, key, direction, threshold, style in metrics:
        rules_value = rules.get(key, 0.0)
        llm_value = llm.get(key, 0.0)
        winner = _comparison_winner(rules_value, llm_value, direction, threshold)
        render = (lambda value: f"{value:.1%}") if style == "percent" else (lambda value: f"{value:.2f}")
        print(f"| {label} | {render(rules_value)} | {render(llm_value)} | {winner} |")
    print("| Mean estimate / budget ratio | "
          f"{rules['mean_estimate_budget_ratio']:.2f} | {llm['mean_estimate_budget_ratio']:.2f} | unclear |")
    print("Distinct areas exclude stops whose area is only the destination city name.")
    print("Interest coverage uses the same word list the rules planner ranks with, so it is biased toward rules.")


def _print_paired_comparison(
    retrieval_rows: list[dict[str, Any]], no_retrieval_rows: list[dict[str, Any]]
) -> None:
    """Compare retrieval and no-retrieval runs on the trips they share."""
    without_by_id = {row["id"]: row for row in no_retrieval_rows}
    pairs = [
        (row, without_by_id[row["id"]])
        for row in retrieval_rows
        if row["id"] in without_by_id and _drafted(row) and _drafted(without_by_id[row["id"]])
    ]
    if not pairs:
        return
    print("\nPaired retrieval comparison (shared drafted trips only)")
    print(f"Shared drafted trips: {len(pairs)}")
    print("| Trip | Checks with retrieval | Checks without | Unsupported with | Unsupported without | Tokens with | Tokens without |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for with_row, without_row in pairs:
        def checks(value: dict[str, Any]) -> str:
            return f"{value.get('checks_passed', 0)}/{value.get('checks_total', 0)}"
        print(
            f"| {with_row['id']} | {checks(with_row)} | {checks(without_row)} | "
            f"{with_row.get('unsupported_stop_rate', 0.0):.1%} | {without_row.get('unsupported_stop_rate', 0.0):.1%} | "
            f"{with_row.get('total_tokens', 0)} | {without_row.get('total_tokens', 0)} |"
        )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.planner == "llm" and not args.live:
        parser.error("--planner llm requires --live")
    if args.planner == "rules" and args.live:
        parser.error("--live requires --planner llm")
    mode = "live" if args.planner == "llm" else "offline"
    suffix = f"_{args.planner}" + ("_no_retrieval" if args.no_retrieval else "") + ".json"
    output_path = RESULTS_DIR / f"results{suffix}"
    trips = json.loads(TRIPS_PATH.read_text(encoding="utf-8"))
    trips = select_trips(trips, args.only, args.max_trips)
    if args.live:
        print("Live evaluation uses the configured model provider and daily quota.")
    results, stopped = evaluate(
        trips, mode, args.no_retrieval, output_path, planner_name=args.planner,
        resume=args.resume, pause_seconds=args.pause_seconds,
    )
    final_path = output_path if mode != "live" or all(_status(row) != "no_draft" for row in results) and len({row['id'] for row in results if _status(row) != 'no_draft'}) == len(trips) else _partial_path(output_path)
    print(f"Results saved to {final_path.relative_to(PROJECT_ROOT)}")
    _print_report(results, stopped, mode=mode, total_trips=len(trips))
    other_name = "llm" if args.planner == "rules" else "rules"
    other_mode = "live" if other_name == "llm" else "offline"
    other_path = RESULTS_DIR / (f"results_{other_name}" + ("_no_retrieval" if args.no_retrieval else "") + ".json")
    if other_name == "llm":
        partial_other = _partial_path(other_path)
        other_path = partial_other if partial_other.exists() and not other_path.exists() else other_path
    other_rows = _read_existing(other_path, other_mode, args.no_retrieval)
    if other_rows:
        if args.planner == "rules":
            _print_comparison(results, other_rows)
        else:
            _print_comparison(other_rows, results)
    paired_suffix = f"_{args.planner}" + ("" if args.no_retrieval else "_no_retrieval") + ".json"
    paired_path = RESULTS_DIR / f"results{paired_suffix}"
    paired_rows = _merge_results(
        _read_existing(paired_path, mode, not args.no_retrieval),
        _read_existing(_partial_path(paired_path), mode, not args.no_retrieval),
    )
    if paired_rows:
        if args.no_retrieval:
            _print_paired_comparison(paired_rows, results)
        else:
            _print_paired_comparison(results, paired_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
