"""Evaluate complete trip plans in offline or live mode."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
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
from backend.app.critic import CRITIC_SETTINGS, DEFAULT_PLANNER_CRITIC
from backend.app.fake_model import create_fake_model
from backend.app.graph.build import planning_graph
from backend.app.graph import nodes
from backend.app import llm
from backend.app.agent import review as agent_review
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
    parser.add_argument("--planner", choices=("rules", "llm", "multi_agent"), default="rules")
    parser.add_argument(
        "--trips", type=Path, default=TRIPS_PATH, metavar="PATH",
        help="Trip fixture JSON (default: eval/trips.json).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use the deterministic sample model (default).")
    mode.add_argument("--live", action="store_true", help="Use the configured model provider and daily quota.")
    retrieval = parser.add_mutually_exclusive_group()
    retrieval.add_argument("--no-retrieval", action="store_true", help="Remove all guide material: no passages or index-derived candidates.")
    retrieval.add_argument("--no-query-ranking", action="store_true", help="Skip query-based retrieval but keep baseline guide candidates.")
    parser.add_argument("--fresh", action="store_true", help="Re-run selected trips and ignore their saved rows.")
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
    parser.add_argument(
        "--critic", choices=CRITIC_SETTINGS, default=DEFAULT_PLANNER_CRITIC,
        help="Critic setting for the planning graph (off, rules or llm).",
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
    request = {
        key: value for key, value in spec.items()
        if key not in {"id", "start_offset_days", "start_date_offset_days"}
    }
    offset = spec.get("start_offset_days")
    if offset is None:
        offset = spec.get("start_date_offset_days")
    request["start_date"] = (
        ((today or datetime.now(timezone.utc).date()) + timedelta(days=int(offset))).isoformat()
        if offset is not None else None
    )
    return request


def _safe_suffix(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def _trips_suffix(trips_path: Path) -> str:
    stem = _safe_suffix(trips_path.stem)
    return "" if not stem or stem == "trips" else f"_{stem}"


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


_GIT_REVISION: str | None = None


def _git_revision() -> str:
    global _GIT_REVISION
    if _GIT_REVISION is None:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=PROJECT_ROOT,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            _GIT_REVISION = result.stdout.strip() or "nogit"
        except Exception:
            _GIT_REVISION = "nogit"
    return _GIT_REVISION


def _code_stamp(no_retrieval: bool = False, no_query_ranking: bool = False) -> str:
    settings = "|".join([
        f"provider_order={os.getenv('LLM_PROVIDER_ORDER', 'primary,secondary')}",
        f"primary_model={os.getenv('LLM_MODEL', 'gemini-1.5-flash')}",
        f"secondary_model={os.getenv('SECONDARY_LLM_MODEL', '')}",
        f"no_retrieval={int(no_retrieval)}",
        f"no_query_ranking={int(no_query_ranking)}",
    ])
    return f"{_git_revision()}:{hashlib.sha256(settings.encode('utf-8')).hexdigest()[:12]}"


def _status(row: dict[str, Any]) -> str:
    if row.get("status") in {"planned", "checks_failed", "no_draft", "model_failure", "error", "infeasible_budget"}:
        return row["status"]
    if not row.get("stops_per_day"):
        return "no_draft"
    return "planned" if row.get("all_checks_passed") else "checks_failed"


def _area_metrics(
    days: list[dict[str, Any]], destination: Any
) -> tuple[list[int], int, int, float]:
    city = str(destination or "").casefold()
    distinct_per_day: list[int] = []
    real_area_stops = 0
    stop_count = 0
    for day in days:
        areas: set[str] = set()
        for stop in day.get("stops", []):
            stop_count += 1
            area = str(stop.get("area") or "").casefold()
            if area and area != city:
                real_area_stops += 1
                areas.add(area)
        distinct_per_day.append(len(areas))
    return distinct_per_day, real_area_stops, stop_count, (
        real_area_stops / stop_count if stop_count else 0.0
    )


def _distinct_areas_per_day(days: list[dict[str, Any]], destination: Any) -> list[int]:
    return _area_metrics(days, destination)[0]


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
    real_area_stops = sum(row.get("real_area_stops", 0) for row in drafted)
    duplicate_stops = sum(row.get("duplicate_stops", 0) for row in drafted)
    stops_without_kind = sum(row.get("stops_without_kind", 0) for row in drafted)
    stop_areas = [
        area_count for row in drafted for area_count in row.get("distinct_areas_per_day", [])
    ]
    budget_ratios = [row["estimate_budget_ratio"] for row in drafted if row.get("estimate_budget_ratio") is not None]
    swaps_applied = sum(int(row.get("swaps_applied", 0)) for row in drafted)
    swaps_rejected = sum(int(row.get("swaps_rejected", 0)) for row in drafted)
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
        "stop_kind_variety": sum(row.get("stop_kind_variety", 0.0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "swaps_applied": swaps_applied,
        "swaps_rejected": swaps_rejected,
        "mean_swaps_applied_per_plan": swaps_applied / drafted_count if drafted_count else 0.0,
        "mean_swaps_rejected_per_plan": swaps_rejected / drafted_count if drafted_count else 0.0,
        "checks_passed_rate": sum(row.get("checks_passed_rate", 0.0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "all_checks_passed_rate": sum(bool(row.get("all_checks_passed")) for row in drafted) / drafted_count if drafted_count else 0.0,
        "interest_coverage": sum(row.get("interest_coverage", 0.0) for row in drafted) / drafted_count if drafted_count else 0.0,
        "real_area_stop_rate": real_area_stops / stop_count if stop_count else 0.0,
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


def _plan_one(
    spec: dict[str, Any], offline: bool, no_retrieval: bool,
    no_query_ranking: bool = False, critic_setting: str = DEFAULT_PLANNER_CRITIC,
    planner_name: str | None = None,
) -> tuple[dict[str, Any], float]:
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
        "critic_setting": "off" if planner_name == "multi_agent" else critic_setting,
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
            patch.object(nodes, "retrieve_baseline_passages", return_value=[]),
            patch.object(nodes, "retrieve_candidate_passages", return_value=[]),
        ])
    elif no_query_ranking:
        patches.extend([
            patch.object(nodes, "retrieve", return_value=[]),
            patch.object(nodes, "retrieve_activity_passages", return_value=[]),
        ])

    started = time.perf_counter()
    try:
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            result = planning_graph.invoke(initial_state)
            if planner_name == "multi_agent" and result.get("draft") is not None:
                review_out = agent_review.run_team_review(result)
                result["draft"] = review_out["draft"]
                result["checks"] = review_out["checks"]
                result["trace"] = (result.get("trace") or []) + review_out["trace"]
                result["multi_agent"] = review_out["review"]
                result["agent_status"] = review_out["review"].get("agent_status")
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
    stamp: str | None = None,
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
    kinds = {str(stop.get("kind")).strip() for stop in stops if stop.get("kind")}
    critic_review = state.get("critic_review") or {}
    swaps_applied = [item for item in (critic_review.get("applied") or []) if isinstance(item, dict)]
    swaps_rejected = [item for item in (critic_review.get("rejected") or []) if isinstance(item, dict)]
    multi_agent = state.get("multi_agent") or None
    if multi_agent:
        agents_info = multi_agent.get("agents") or {}
        multi_agent = {
            "agent_status": multi_agent.get("agent_status"),
            "reason": multi_agent.get("reason"),
            "agents_run": [name for name, info in agents_info.items() if info.get("status") not in {None, "skipped"}],
            "agents_skipped": multi_agent.get("skipped_agents") or {},
            "proposals": {name: int(info.get("proposals") or 0) for name, info in agents_info.items()},
            "applied": int((multi_agent.get("editor") or {}).get("applied") or 0),
            "skipped": int((multi_agent.get("editor") or {}).get("skipped") or 0),
            "conflicts": len(multi_agent.get("conflicts") or []),
            "plan_changed": bool(multi_agent.get("plan_changed")),
            "checks_before": multi_agent.get("checks_before"),
            "checks_after": multi_agent.get("checks_after"),
            "estimate_before_inr": multi_agent.get("estimate_before_inr"),
            "estimate_after_inr": multi_agent.get("estimate_after_inr"),
            "travel_minutes_before": multi_agent.get("travel_minutes_before"),
            "travel_minutes_after": multi_agent.get("travel_minutes_after"),
            "agent_tokens": {name: int(info.get("tokens") or 0) for name, info in agents_info.items()},
            "agent_calls": {name: int(info.get("calls") or 0) for name, info in agents_info.items()},
            "editor_tokens": int((multi_agent.get("editor") or {}).get("tokens") or 0),
            "editor_calls": int((multi_agent.get("editor") or {}).get("calls") or 0),
            "seconds": multi_agent.get("seconds"),
            "fallback": multi_agent.get("agent_status") == "fallback",
        }
    distinct_areas_per_day, real_area_stops, area_stop_count, real_area_stop_rate = _area_metrics(
        days, request.get("destination")
    )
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
        "mode": "multi_agent" if planner_name == "multi_agent" else "workflow",
        "agent_status": state.get("agent_status"),
        "multi_agent": multi_agent,
        "critic": state.get("critic_setting") or DEFAULT_PLANNER_CRITIC,
        "stamp": stamp,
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
        "stop_kind_variety": len(kinds) / len(stops) if stops else 0.0,
        "swaps_applied": len(swaps_applied),
        "swaps_rejected": len(swaps_rejected),
        "interest_coverage": trip_interest_coverage(request.get("interests", []), stops),
        "distinct_areas_per_day": distinct_areas_per_day,
        "real_area_stops": real_area_stops,
        "real_area_stop_rate": real_area_stop_rate if area_stop_count else 0.0,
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


def _payload_retrieval_flags(data: dict[str, Any]) -> tuple[bool, bool]:
    no_retrieval = bool(data.get("no_retrieval"))
    if "no_query_ranking" in data:
        no_query_ranking = bool(data.get("no_query_ranking"))
    else:
        no_query_ranking = no_retrieval
    return no_retrieval, no_query_ranking


def _read_existing(
    path: Path, mode: str, no_retrieval: bool, no_query_ranking: bool = False
) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_no_retrieval, saved_no_query_ranking = _payload_retrieval_flags(data)
        if data.get("mode") == mode and saved_no_retrieval == no_retrieval and saved_no_query_ranking == no_query_ranking:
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


def _save(
    path: Path, mode: str, no_retrieval: bool, results: list[dict[str, Any]], stopped: bool,
    *, no_query_ranking: bool = False, stamp: str | None = None,
    selected_ids: set[str] | None = None, critic_setting: str = DEFAULT_PLANNER_CRITIC,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    summary_rows = (
        [row for row in results if row.get("id") in selected_ids]
        if selected_ids is not None else results
    )
    payload = {
        "mode": mode,
        "no_retrieval": no_retrieval,
        "no_query_ranking": no_query_ranking,
        "critic": critic_setting,
        "stamp": stamp,
        "complete": not stopped,
        "stopped_at_daily_cap": stopped,
        "summary": summarize(summary_rows),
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
    planner: Callable[[dict[str, Any], bool, bool], tuple[dict[str, Any], float]] | None = None,
    quota_count: Callable[[], int] = get_model_call_count,
    planner_name: str | None = None,
    *,
    resume: bool = True,
    fresh: bool = False,
    no_query_ranking: bool = False,
    pause_seconds: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
    critic_setting: str = DEFAULT_PLANNER_CRITIC,
) -> tuple[list[dict[str, Any]], bool]:
    partial_path = _partial_path(output_path) if mode == "live" else output_path
    stamp = _code_stamp(no_retrieval=no_retrieval, no_query_ranking=no_query_ranking)
    selected_ids = {trip["id"] for trip in trips}
    saved_rows = (
        _merge_results(
            _read_existing(output_path, mode, no_retrieval, no_query_ranking),
            _read_existing(partial_path, mode, no_retrieval, no_query_ranking),
        )
        if mode == "live" and partial_path != output_path
        else _read_existing(output_path, mode, no_retrieval, no_query_ranking)
    )

    keep_ids: set[str] = set()
    stale_count = 0
    ignored_selected = 0
    if fresh or not resume:
        ignored_selected = sum(row.get("id") in selected_ids for row in saved_rows)
        keep_ids = {row.get("id") for row in saved_rows if row.get("id") not in selected_ids}
        if fresh and ignored_selected:
            print(f"Fresh run: ignored {ignored_selected} saved rows for selected trips.")
    else:
        for row in saved_rows:
            row_id = row.get("id")
            if row_id not in selected_ids:
                keep_ids.add(row_id)
            elif row.get("stamp") == stamp:
                keep_ids.add(row_id)
            else:
                stale_count += 1
        if stale_count:
            print(f"{stale_count} rows came from older code and were re-run")
    results = [row for row in saved_rows if row.get("id") in keep_ids]
    completed = {
        row["id"] for row in results
        if row.get("id") in selected_ids and row.get("stamp") == stamp and _drafted(row)
    }

    if planner is None:
        def run_planner(spec, offline, retrieval_off):
            return _plan_one(
                spec, offline, retrieval_off, no_query_ranking, critic_setting,
                planner_name=planner_name,
            )
    else:
        run_planner = planner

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
            state, seconds = run_planner(trip, mode == "offline", no_retrieval)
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
                "critic_setting": critic_setting,
            }
            seconds = 0.0
        after = quota_count() if mode == "live" else 0
        after_tokens = llm.total_token_usage()
        tokens = {key: after_tokens[key] - before_tokens[key] for key in before_tokens}
        row = _record(
            trip, state, seconds, after - before,
            planner_name or ("rules" if mode == "offline" else "llm"),
            tokens=tokens,
            stamp=stamp,
        )
        results = _merge_results(results, [row])
        if _drafted(row):
            completed.add(trip["id"])
        _save(
            partial_path, mode, no_retrieval, results, stopped=False,
            no_query_ranking=no_query_ranking, stamp=stamp, selected_ids=selected_ids,
            critic_setting=critic_setting,
        )
    attempted = {row["id"] for row in results if row.get("id") in selected_ids}
    if selected_ids - attempted:
        stopped_at_cap = stopped_at_cap or mode == "live"
    terminal_ids = {
        row["id"] for row in results
        if row.get("id") in selected_ids and _status(row) in {"planned", "checks_failed", "infeasible_budget"}
    }
    final_path = output_path if mode != "live" or terminal_ids == selected_ids else partial_path
    _save(
        final_path, mode, no_retrieval, results, stopped_at_cap,
        no_query_ranking=no_query_ranking, stamp=stamp, selected_ids=selected_ids,
        critic_setting=critic_setting,
    )
    return results, stopped_at_cap


def _print_report(
    results: list[dict[str, Any]], stopped: bool, *, mode: str = "offline",
    total_trips: int | None = None, selected_ids: set[str] | None = None,
    omitted_rows: int = 0, retrieval_note: str | None = None,
    trips_file: str | None = None,
) -> None:
    report_ids = set(selected_ids) if selected_ids is not None else {row.get("id") for row in results}
    rows = [row for row in results if row.get("id") in report_ids]
    row_ids = {row.get("id") for row in rows}
    missing = len(report_ids - row_ids)
    total = len(report_ids) if selected_ids is not None else (total_trips if total_trips is not None else len(rows))
    no_draft = sum(_status(row) == "no_draft" for row in rows) + missing
    if omitted_rows:
        print(f"Saved rows left out of this report: {omitted_rows}")
    if missing:
        print(f"Selected trips without a saved row: {missing}")
    print(f"Trips without a draft: {no_draft} of {total}")
    print("| Trip | Planner | Status / cause | Checks | Revisions | Unresolved | Unsupported | Duplicates | No kind | Interest coverage | Areas/day | Estimate / budget (INR) | Seconds | Calls |")
    print("|---|---|---|---|---:|---|---:|---:|---:|---:|---|---:|---:|---:|")
    for row in rows:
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
    summary = summarize(rows)
    print("\nSummary")
    if trips_file:
        print(f"Trips file: {trips_file}")
    if retrieval_note:
        print(retrieval_note)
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
    print(f"Stops with a real area: {summary['real_area_stop_rate']:.1%}")
    print(f"Mean distinct real areas per day: {summary['mean_distinct_areas_per_day']:.2f}")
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
        normalized_rows = []
        for row in rows:
            days = (row.get("plan") or {}).get("days") or []
            destination = row.get("destination") or (row.get("request") or {}).get("destination")
            distinct, real_stops, _, real_rate = _area_metrics(days, destination)
            normalized_rows.append(dict(
                row,
                distinct_areas_per_day=distinct,
                real_area_stops=real_stops,
                real_area_stop_rate=real_rate,
            ))
        return normalized_rows

    rules = summarize(normalized(rules_shared))
    llm = summarize(normalized(llm_shared))
    metrics = [
        ("Checks passed", "checks_passed_rate", "higher", 0.05, "percent"),
        ("Trips passing every check", "all_checks_passed_rate", "higher", 0.05, "percent"),
        ("Unsupported stops", "unsupported_stop_rate", "lower", 0.05, "percent"),
        ("Duplicate stops per plan", "mean_duplicate_stops_per_plan", "lower", 0.1, "number"),
        ("Stops without kind", "stop_kind_missing_rate", "lower", 0.05, "percent"),
        ("Interest coverage", "interest_coverage", "higher", 0.05, "percent"),
        ("Stops with a real area", "real_area_stop_rate", "higher", 0.05, "percent"),
        ("Distinct real areas per day", "mean_distinct_areas_per_day", "lower", 0.5, "number"),
        ("Budget pass rate", "budget_pass_rate", "higher", 0.05, "percent"),
        ("Seconds per trip", "mean_seconds", "lower", 0.25, "number"),
        ("Real calls per trip", "mean_real_model_calls", "lower", 0.25, "number"),
    ]
    area_gate = rules["real_area_stop_rate"] < 0.8 or llm["real_area_stop_rate"] < 0.8
    print(f"Shared drafted trips: {len(shared_ids)}")
    print("| Metric | rules | llm | Clearly better |")
    print("|---|---:|---:|---|")
    for label, key, direction, threshold, style in metrics:
        rules_value = rules.get(key, 0.0)
        llm_value = llm.get(key, 0.0)
        if key == "mean_distinct_areas_per_day" and area_gate:
            winner = "unclear"
        else:
            winner = _comparison_winner(rules_value, llm_value, direction, threshold)
        render = (lambda value: f"{value:.1%}") if style == "percent" else (lambda value: f"{value:.2f}")
        print(f"| {label} | {render(rules_value)} | {render(llm_value)} | {winner} |")
    print("| Mean estimate / budget ratio | "
          f"{rules['mean_estimate_budget_ratio']:.2f} | {llm['mean_estimate_budget_ratio']:.2f} | unclear |")
    if area_gate:
        print(
            "Area winner not marked: real-area coverage is below 80% for rules "
            f"({rules['real_area_stop_rate']:.1%}) or llm ({llm['real_area_stop_rate']:.1%})."
        )
    print("Distinct real areas exclude stops whose area is missing or only the destination city name.")
    print("Interest coverage uses the same word list the rules planner ranks with, so it is biased toward rules.")


CRITIC_COMPARISON_METRICS = (
    ("Interest coverage", "interest_coverage", "higher", 0.05, "percent"),
    ("Stops with a real area", "real_area_stop_rate", "higher", 0.05, "percent"),
    ("Distinct real areas per day", "mean_distinct_areas_per_day", "higher", 0.5, "number"),
    ("Duplicate stops per plan", "mean_duplicate_stops_per_plan", "lower", 0.1, "number"),
    ("Stop kind variety", "stop_kind_variety", "higher", 0.05, "percent"),
    ("Real calls per trip", "mean_real_model_calls", "lower", 0.25, "number"),
    ("Tokens per drafted trip", "mean_tokens_per_drafted_trip", "lower", 100.0, "number"),
)


def _multi_winner(values: dict[str, float], direction: str, threshold: float) -> str:
    """Name the best setting only when it clearly beats the runner-up."""
    if len(values) < 2:
        return "unclear"
    ordered = sorted(values.items(), key=lambda item: item[1], reverse=direction == "higher")
    _, best_value = ordered[0]
    runner_value = ordered[1][1]
    if abs(best_value - runner_value) < threshold:
        return "unclear"
    return ordered[0][0]


def _print_critic_comparison(settings_rows: dict[str, list[dict[str, Any]]]) -> None:
    """Compare critic settings on the trips drafted under every setting."""
    drafts_by_setting = {
        setting: {row["id"]: row for row in rows if _drafted(row)}
        for setting, rows in settings_rows.items()
    }
    print("\nCritic comparison")
    if len(drafts_by_setting) < 2:
        print("Only one critic setting has saved results; comparison skipped.")
        return
    shared_ids = set.intersection(*(set(rows) for rows in drafts_by_setting.values()))
    if not shared_ids:
        print("No trips were drafted under every critic setting; comparison skipped.")
        return
    print(f"Shared drafted trips: {len(shared_ids)}")
    summaries = {
        setting: summarize([rows[trip_id] for trip_id in sorted(shared_ids)])
        for setting, rows in drafts_by_setting.items()
    }
    settings = sorted(summaries)
    print("| Metric | " + " | ".join(settings) + " | Clearly better |")
    print("|---|" + "---:|" * (len(settings) + 1))
    for label, key, direction, threshold, style in CRITIC_COMPARISON_METRICS:
        values = {setting: summaries[setting].get(key, 0.0) for setting in settings}
        winner = _multi_winner(values, direction, threshold)
        render = (lambda value: f"{value:.1%}") if style == "percent" else (lambda value: f"{value:.2f}")
        cells = " | ".join(render(values[setting]) for setting in settings)
        print(f"| {label} | {cells} | {winner} |")
    applied = {setting: summaries[setting]["mean_swaps_applied_per_plan"] for setting in settings}
    rejected = {setting: summaries[setting]["mean_swaps_rejected_per_plan"] for setting in settings}
    print("| Swaps applied per plan | " + " | ".join(f"{applied[s]:.2f}" for s in settings) + " | not scored |")
    print("| Swaps rejected per plan | " + " | ".join(f"{rejected[s]:.2f}" for s in settings) + " | not scored |")
    print("A swap count is reported but not scored: more swaps is not better or worse on its own.")
    print("Interest coverage uses the same word list the rules critic reads, so it is biased toward the rules setting.")
    print("Cached answers hide timing and tokens, and the sample is small.")


def _print_team_comparison(workflow_rows: list[dict[str, Any]], team_rows: list[dict[str, Any]]) -> None:
    """Compare the standard live workflow with team review on shared drafted trips."""
    workflow_ids = {row.get("id") for row in workflow_rows if _drafted(row)}
    team_ids = {row.get("id") for row in team_rows if _drafted(row)}
    shared_ids = workflow_ids & team_ids
    print("\nSingle pipeline vs team review")
    if not shared_ids:
        print("No trips were drafted by both planners; comparison skipped.")
        return
    workflow_shared = [row for row in workflow_rows if row.get("id") in shared_ids]
    team_shared = [row for row in team_rows if row.get("id") in shared_ids]
    workflow = summarize(workflow_shared)
    team = summarize(team_shared)
    team_rows_all = [row for row in team_rows if _drafted(row)]
    fallback_count = sum(1 for row in team_rows_all if (row.get("multi_agent") or {}).get("fallback"))
    changed_count = sum(1 for row in team_rows_all if (row.get("multi_agent") or {}).get("plan_changed"))
    print(f"Shared drafted trips: {len(shared_ids)}")
    print("| Metric | workflow | team review | Clearly better |")
    print("|---|---:|---:|---|")
    metrics = [
        ("Checks passed", "checks_passed_rate", "higher", 0.05, "percent"),
        ("Trips passing every check", "all_checks_passed_rate", "higher", 0.05, "percent"),
        ("Unsupported stops", "unsupported_stop_rate", "lower", 0.05, "percent"),
        ("Interest coverage", "interest_coverage", "higher", 0.05, "percent"),
        ("Budget pass rate", "budget_pass_rate", "higher", 0.05, "percent"),
        ("Seconds per trip", "mean_seconds", "lower", 0.25, "number"),
        ("Tokens per drafted trip", "mean_tokens_per_drafted_trip", "lower", 100.0, "number"),
    ]
    for label, key, direction, threshold, style in metrics:
        left = workflow.get(key, 0.0)
        right = team.get(key, 0.0)
        winner = _multi_winner({"workflow": left, "team_review": right}, direction, threshold)
        render = (lambda value: f"{value:.1%}") if style == "percent" else (lambda value: f"{value:.2f}")
        print(f"| {label} | {render(left)} | {render(right)} | {winner} |")
    print(f"| Estimate change where review ran | - | {changed_count}/{len(team_rows_all)} plans changed | not scored |")
    print(f"| Fallback rate | - | {fallback_count}/{len(team_rows_all)} fell back | not scored |")
    print(f"| Cost per plan (tokens) | {workflow.get('mean_tokens_per_drafted_trip', 0.0):.0f} | {team.get('mean_tokens_per_drafted_trip', 0.0):.0f} | not scored |")
    print("Limits: small sample, cached answers, parallel calls serialised by provider pacing, "
          "interest coverage biased toward the rules lexicon, and few trips where a change was possible.")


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
    if args.planner in {"llm", "multi_agent"} and not args.live:
        parser.error(f"--planner {args.planner} requires --live")
    if args.planner == "rules" and args.live:
        parser.error("--live requires --planner llm or multi_agent")
    mode = "live" if args.planner in {"llm", "multi_agent"} else "offline"
    retrieval_suffix = (
        "_no_retrieval" if args.no_retrieval
        else "_no_query_ranking" if args.no_query_ranking else ""
    )
    critic_suffix = "" if args.critic == DEFAULT_PLANNER_CRITIC else f"_critic_{args.critic}"
    trips_path = args.trips if args.trips.is_absolute() else PROJECT_ROOT / args.trips
    trips_suffix = _trips_suffix(trips_path)
    output_path = RESULTS_DIR / f"results_{args.planner}{retrieval_suffix}{critic_suffix}{trips_suffix}.json"
    trips = json.loads(trips_path.read_text(encoding="utf-8"))
    trips = select_trips(trips, args.only, args.max_trips)
    selected_ids = {trip["id"] for trip in trips}
    if args.live:
        print("Live evaluation uses the configured model provider and daily quota.")
    results, stopped = evaluate(
        trips, mode, args.no_retrieval, output_path, planner_name=args.planner,
        resume=args.resume, fresh=args.fresh, no_query_ranking=args.no_query_ranking,
        pause_seconds=args.pause_seconds, critic_setting=args.critic,
    )
    reported = [row for row in results if row.get("id") in selected_ids]
    terminal_ids = {
        row["id"] for row in reported
        if _status(row) in {"planned", "checks_failed", "infeasible_budget"}
    }
    final_path = (
        output_path if mode != "live" or terminal_ids == selected_ids
        else _partial_path(output_path)
    )
    print(f"Results saved to {final_path.relative_to(PROJECT_ROOT)}")
    retrieval_note = (
        "This run removed all guide material: no retrieved passages and no index-derived candidates; "
        "stops are free text and unverified without sources."
        if args.no_retrieval else
        "This run skipped query-based retrieval but kept baseline guide candidates."
        if args.no_query_ranking else None
    )
    _print_report(
        reported, stopped, mode=mode, total_trips=len(trips),
        selected_ids=selected_ids, omitted_rows=len(results) - len(reported),
        retrieval_note=retrieval_note, trips_file=_display_path(trips_path),
    )
    other_name = {"rules": "llm", "llm": "rules", "multi_agent": "llm"}[args.planner]
    other_mode = "live" if other_name in {"llm", "multi_agent"} else "offline"
    other_path = RESULTS_DIR / f"results_{other_name}{retrieval_suffix}{trips_suffix}.json"
    if other_name == "llm":
        partial_other = _partial_path(other_path)
        other_path = partial_other if partial_other.exists() and not other_path.exists() else other_path
    other_rows = _read_existing(other_path, other_mode, args.no_retrieval, args.no_query_ranking)
    if other_rows:
        if args.planner == "multi_agent":
            _print_team_comparison(other_rows, reported)
        elif args.planner == "rules":
            _print_comparison(reported, other_rows)
        else:
            _print_comparison(other_rows, reported)
    settings_rows = {args.critic: results}
    for setting in CRITIC_SETTINGS:
        if setting == args.critic:
            continue
        suffix = "" if setting == DEFAULT_PLANNER_CRITIC else f"_critic_{setting}"
        setting_path = RESULTS_DIR / f"results_{args.planner}{retrieval_suffix}{suffix}{trips_suffix}.json"
        setting_rows = _read_existing(setting_path, mode, args.no_retrieval, args.no_query_ranking)
        if mode == "live":
            setting_rows = _merge_results(
                setting_rows,
                _read_existing(_partial_path(setting_path), mode, args.no_retrieval, args.no_query_ranking),
            )
        if setting_rows:
            settings_rows[setting] = setting_rows
    if len(settings_rows) >= 2:
        _print_critic_comparison(settings_rows)
    if args.no_query_ranking:
        return 0
    paired_suffix = f"_{args.planner}" + ("" if args.no_retrieval else "_no_retrieval")
    paired_path = RESULTS_DIR / f"results{paired_suffix}{trips_suffix}.json"
    paired_flags = (not args.no_retrieval, False)
    paired_rows = _merge_results(
        _read_existing(paired_path, mode, *paired_flags),
        _read_existing(_partial_path(paired_path), mode, *paired_flags),
    )
    if paired_rows:
        if args.no_retrieval:
            _print_paired_comparison(paired_rows, reported)
        else:
            _print_paired_comparison(reported, paired_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
