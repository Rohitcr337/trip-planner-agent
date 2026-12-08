import json
import pytest
from types import SimpleNamespace
from unittest.mock import patch

from backend.app.quota import ModelCallLimitReached
from scripts import eval_trips


def _state(revisions=0, passed=True, stops=None):
    stops = stops if stops is not None else [
        {"name": "Museum", "est_cost_inr": 20, "unverified": False},
        {"name": "Market", "est_cost_inr": 0, "unverified": True},
    ]
    return {
        "request": {"destination": "Jaipur", "days": 2, "budget": 5000},
        "draft": {"days": [{"day": 1, "stops": stops}, {"day": 2, "stops": []}]},
        "live_data": {"costs": {
            "complete": True,
            "local_transport_per_day": 10,
            "meal_budget": 5,
            "stay_budget_per_night": 20,
        }},
        "checks": [{"name": name, "passed": passed, "reason": "ok"}
                   for name in eval_trips.REQUIRED_CHECKS],
        "revisions": revisions,
        "unresolved": [],
    }


def test_summary_metrics_use_completed_trip_values():
    first = {
        "status": "planned",
        "all_checks_passed": True, "revisions": 0, "unverified_stops": 1,
        "stops_per_day": [2, 0], "seconds": 2.0,
    }
    second = {
        "status": "planned",
        "all_checks_passed": True, "revisions": 1, "unverified_stops": 0,
        "stops_per_day": [1], "seconds": 4.0,
    }
    assert eval_trips.summarize([first, second]) == {
        "trips": 2,
        "drafted_trips": 2,
        "trips_without_draft": 0,
        "first_draft_pass_rate": 0.5,
        "pass_after_revision_rate": 0.5,
        "mean_revisions": 0.5,
        "unverified_stop_rate": 1 / 3,
        "unsupported_stop_rate": 1 / 3,
        "candidate_stop_rate": 0.0,
        "duplicate_stops": 0,
        "mean_duplicate_stops_per_plan": 0.0,
        "stops_without_kind": 0,
        "stop_kind_missing_rate": 0.0,
        "checks_passed_rate": 0.0,
        "all_checks_passed_rate": 1.0,
        "interest_coverage": 0.0,
        "mean_distinct_areas_per_day": 0.0,
        "mean_estimate_budget_ratio": 0.0,
        "budget_pass_rate": 0.0,
        "mean_real_model_calls": 0.0,
        "empty_days": 1,
        "mean_seconds": 3.0,
    }


def test_old_completed_rows_without_grounding_metrics_are_rechecked(tmp_path):
    path = tmp_path / "results_offline.json"
    path.write_text(json.dumps({
        "mode": "offline", "no_retrieval": False,
        "results": [{"id": "old", "status": "planned", "checks": {"budget": True}}],
    }), encoding="utf-8")
    assert eval_trips._read_existing(path, "offline", False) == []


def test_live_stops_at_cap_and_resumes_by_skipping_saved_trips(tmp_path):
    trips = [{"id": f"trip-{index}"} for index in range(3)]
    count = {"value": 12}
    seen = []

    def planner(trip, offline, no_retrieval):
        seen.append(trip["id"])
        count["value"] += 1
        return _state(), 0.25

    output_path = tmp_path / "results_live.json"
    saved, stopped = eval_trips.evaluate(
        trips, "live", False, output_path, planner=planner,
        quota_count=lambda: count["value"],
    )
    assert stopped is True
    assert [row["id"] for row in saved] == ["trip-0"]
    assert saved[0]["real_model_calls"] == 1
    partial_path = eval_trips._partial_path(output_path)
    assert json.loads(partial_path.read_text())["stopped_at_daily_cap"] is True
    assert not output_path.exists()

    count["value"] = 0
    seen.clear()
    resumed, stopped = eval_trips.evaluate(
        trips, "live", False, output_path, planner=planner,
        quota_count=lambda: count["value"],
    )
    assert stopped is False
    assert seen == ["trip-1", "trip-2"]
    assert [row["id"] for row in resumed] == ["trip-0", "trip-1", "trip-2"]
    assert output_path.exists()


def test_mid_trip_cap_failure_keeps_completed_results_for_resume(tmp_path):
    trips = [{"id": "trip-0"}, {"id": "trip-1"}]
    path = tmp_path / "results_live.json"
    first_calls = []

    def interrupted_planner(trip, offline, no_retrieval):
        first_calls.append(trip["id"])
        if trip["id"] == "trip-1":
            raise ModelCallLimitReached("limit reached")
        return _state(), 0.1

    results, stopped = eval_trips.evaluate(
        trips, "live", False, path, planner=interrupted_planner, quota_count=lambda: 0,
    )
    assert stopped is True
    assert [row["id"] for row in results] == ["trip-0"]

    resumed_calls = []

    def resumed_planner(trip, offline, no_retrieval):
        resumed_calls.append(trip["id"])
        return _state(), 0.1

    results, stopped = eval_trips.evaluate(
        trips, "live", False, path, planner=resumed_planner, quota_count=lambda: 0,
    )
    assert stopped is False
    assert first_calls == ["trip-0", "trip-1"]
    assert resumed_calls == ["trip-1"]
    assert [row["id"] for row in results] == ["trip-0", "trip-1"]


def test_flags_default_to_offline_and_support_live_and_no_retrieval():
    parser = eval_trips.build_parser()
    assert parser.parse_args([]).planner == "rules"
    assert parser.parse_args([]).live is False
    assert parser.parse_args(["--offline"]).offline is True
    live = parser.parse_args(["--planner", "llm", "--live", "--no-retrieval"])
    assert live.live is True
    assert live.no_retrieval is True
    assert parser.parse_args(["--planner", "llm", "--live"]).planner == "llm"


def test_llm_planner_requires_live_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(eval_trips, "RESULTS_DIR", tmp_path)
    with pytest.raises(SystemExit):
        eval_trips.main(["--planner", "llm"])


def test_no_retrieval_flag_is_passed_to_planner(tmp_path):
    seen = []

    def planner(trip, offline, no_retrieval):
        seen.append((offline, no_retrieval))
        return _state(), 0.1

    rows, _ = eval_trips.evaluate(
        [{"id": "test"}], "offline", True, tmp_path / "out.json", planner=planner,
    )
    assert seen == [(True, True)]
    assert rows[0]["planner"] == "rules"


def test_rules_and_llm_planners_share_the_graph_with_only_rules_getting_fake_model():
    states = []
    spec = {
        "id": "fixture", "destination": "Jaipur", "days": 1, "budget": 5000,
        "interests": ["history"], "style": "relaxed",
    }
    with patch.object(
        eval_trips, "planning_graph",
        SimpleNamespace(invoke=lambda state: states.append(state) or {"draft": None}),
    ):
        eval_trips._plan_one(spec, True, True)
        eval_trips._plan_one(spec, False, True)
    assert states[0]["fake_model"] is not None
    assert states[1]["fake_model"] is None
    assert states[0]["request"] == states[1]["request"]


def test_no_draft_status_records_cause_and_pass_rates_exclude_it():
    state = _state()
    state["draft"] = None
    state["draft_error"] = "Gemini timeout"
    row = eval_trips._record(
        {"id": "missing", **state["request"]}, state, 1.0, 2
    )
    assert row["status"] == "no_draft"
    assert row["cause"] == "Gemini timeout"
    summary = eval_trips.summarize([row, {
        "status": "planned", "all_checks_passed": True, "revisions": 0,
        "unverified_stops": 0, "stops_per_day": [1], "seconds": 1.0,
    }])
    assert summary["trips_without_draft"] == 1
    assert summary["first_draft_pass_rate"] == 1.0


def test_record_reports_unsupported_stops_and_rate():
    state = _state(stops=[
        {"name": "Supported", "est_cost_inr": 1, "unverified": False},
        {"name": "Unsupported", "est_cost_inr": 1, "unverified": True},
    ])
    row = eval_trips._record({"id": "grounding", **state["request"]}, state, 1.0, 0)
    assert row["unsupported_stops"] == 1
    assert row["unsupported_stop_rate"] == 0.5


def test_record_reports_candidate_coverage_duplicates_and_missing_kind():
    state = _state(stops=[
        {"name": "Amber Fort", "candidate_id": 1, "kind": "sight", "est_cost_inr": 1},
        {"name": "amber fort", "candidate_id": 2, "kind": "sight", "est_cost_inr": 1},
        {"name": "Unclassified", "candidate_id": None, "kind": None, "est_cost_inr": 1},
    ])
    row = eval_trips._record({"id": "metrics", **state["request"]}, state, 1.0, 0)
    assert row["candidate_stop_rate"] == 2 / 3
    assert row["duplicate_stops"] == 1
    assert row["stops_without_kind"] == 1


def test_record_tracks_interest_coverage_area_spread_and_budget_ratio():
    state = _state(stops=[
        {"name": "Amber Fort", "area": "Amer", "kind": "sight", "excerpt": "Historic royal fort with heritage rooms.", "est_cost_inr": 100},
        {"name": "Baga Beach", "area": "North Goa", "kind": "sight", "excerpt": "A sandy beach along the coastline.", "est_cost_inr": 100},
    ])
    state["request"]["interests"] = ["history", "beaches"]
    row = eval_trips._record({"id": "metrics", **state["request"]}, state, 1.0, 2, "rules")
    assert row["planner"] == "rules"
    assert row["interest_coverage"] == 1.0
    assert row["distinct_areas_per_day"] == [2, 0]
    assert row["estimate_budget_ratio"] == row["estimate_inr"] / 5000
    assert row["checks_passed"] == len(eval_trips.REQUIRED_CHECKS)


def test_comparison_report_marks_clear_winner_only(capsys):
    rules = [{
        "id": "trip", "status": "planned", "all_checks_passed": True,
        "revisions": 0, "unverified_stops": 0, "unsupported_stops": 0,
        "stops_per_day": [2], "seconds": 1.0, "real_model_calls": 0,
        "checks": {"budget": True}, "checks_passed_rate": 1.0,
        "interest_coverage": 0.5, "distinct_areas_per_day": [2],
        "estimate_budget_ratio": 0.8, "duplicate_stops": 0,
        "stops_without_kind": 0,
    }]
    llm = [{
        **rules[0], "all_checks_passed": False, "checks_passed_rate": 0.5,
        "interest_coverage": 1.0, "distinct_areas_per_day": [3],
        "seconds": 8.0, "real_model_calls": 2, "checks": {"budget": False},
        "estimate_budget_ratio": 1.2,
    }]
    eval_trips._print_comparison(rules, llm)
    output = capsys.readouterr().out
    assert "| Metric | rules | llm | Clearly better |" in output
    assert "Checks passed" in output and "rules" in output and "llm" in output
    assert "Mean estimate / budget ratio" in output


def test_resume_retries_no_draft_rows_but_skips_drafted_rows(tmp_path):
    trips = [{"id": "planned"}, {"id": "unavailable"}]
    path = tmp_path / "results_live.json"

    def first_run(trip, offline, no_retrieval):
        if trip["id"] == "unavailable":
            return {**_state(), "draft": None, "draft_error": "secondary timeout"}, 0.2
        return _state(), 0.1

    eval_trips.evaluate(
        trips, "live", False, path, planner=first_run, quota_count=lambda: 0
    )
    calls = []

    def second_run(trip, offline, no_retrieval):
        calls.append(trip["id"])
        return _state(), 0.3

    rows, stopped = eval_trips.evaluate(
        trips, "live", False, path, planner=second_run, quota_count=lambda: 0
    )
    assert calls == ["unavailable"]
    assert stopped is False
    assert [row["status"] for row in rows] == ["planned", "planned"]


def test_more_than_half_without_draft_writes_only_partial_and_warns(tmp_path, capsys):
    trips = [{"id": str(index)} for index in range(3)]
    path = tmp_path / "results_live.json"

    def unavailable(trip, offline, no_retrieval):
        return {**_state(), "draft": None, "draft_error": "provider timeout"}, 1.0

    rows, stopped = eval_trips.evaluate(
        trips, "live", False, path, planner=unavailable, quota_count=lambda: 0
    )
    eval_trips._print_report(rows, stopped, mode="live", total_trips=len(trips))
    output = capsys.readouterr().out
    assert "Trips without a draft: 3 of 3" in output
    assert "Evaluation not meaningful: the model was unavailable" in output
    assert eval_trips._partial_path(path).exists()
    assert not path.exists()


def test_live_does_not_start_trip_with_too_few_estimated_calls_left(tmp_path):
    trips = [{"id": "trip-0"}]
    called = []
    rows, stopped = eval_trips.evaluate(
        trips, "live", False, tmp_path / "results_live.json",
        planner=lambda *args: (called.append(args) or (_state(), 0.1)),
        quota_count=lambda: 13,
    )
    assert rows == []
    assert stopped is True
    assert called == []

