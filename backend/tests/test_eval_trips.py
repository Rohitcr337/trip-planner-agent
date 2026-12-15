import json
import tempfile
from datetime import date
from pathlib import Path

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
        "prompt_tokens": 10, "completion_tokens": 5,
    }
    second = {
        "status": "planned",
        "all_checks_passed": True, "revisions": 1, "unverified_stops": 0,
        "stops_per_day": [1], "seconds": 4.0,
        "prompt_tokens": 4, "completion_tokens": 1,
    }
    assert eval_trips.summarize([first, second]) == {
        "trips": 2,
        "drafted_trips": 2,
        "trips_without_draft": 0,
        "infeasible_budget": 0,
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
        "stop_kind_variety": 0.0,
        "swaps_applied": 0,
        "swaps_rejected": 0,
        "mean_swaps_applied_per_plan": 0.0,
        "mean_swaps_rejected_per_plan": 0.0,
        "checks_passed_rate": 0.0,
        "all_checks_passed_rate": 1.0,
        "interest_coverage": 0.0,
        "real_area_stop_rate": 0.0,
        "mean_distinct_areas_per_day": 0.0,
        "mean_estimate_budget_ratio": 0.0,
        "budget_pass_rate": 0.0,
        "mean_real_model_calls": 0.0,
        "total_prompt_tokens": 14,
        "total_completion_tokens": 6,
        "total_tokens": 20,
        "mean_tokens_per_drafted_trip": 10.0,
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


def test_planner_comparison_uses_only_shared_drafted_trips(capsys):
    def row(trip_id, drafted=True, area="Amer"):
        plan = {"days": [{"day": 1, "stops": [{"name": "Stop", "area": area}]}]} if drafted else None
        return {
            "id": trip_id, "plan": plan, "status": "planned" if drafted else "no_draft",
            "all_checks_passed": drafted, "revisions": 0, "unverified_stops": 0,
            "stops_per_day": [1] if drafted else [], "seconds": 1.0,
            "estimate_budget_ratio": 0.5, "checks": {"budget": True},
            "checks_passed_rate": 1.0, "interest_coverage": 0.0,
            "distinct_areas_per_day": [1], "real_model_calls": 0,
            "destination": "Jaipur",
        }

    eval_trips._print_comparison(
        [row("shared"), row("rules-only")],
        [row("shared"), row("llm-only")],
    )
    out = capsys.readouterr().out
    assert "Shared drafted trips: 1" in out
    assert "biased toward rules" in out
    assert "destination city name" in out


def test_paired_comparison_lists_only_trips_drafted_in_both_runs(capsys):
    def row(trip_id, drafted=True):
        return {
            "id": trip_id, "plan": {"days": []} if drafted else None,
            "status": "planned" if drafted else "no_draft",
            "checks_passed": 1, "checks_total": 1, "unsupported_stop_rate": 0.0,
            "total_tokens": 10,
        }

    eval_trips._print_paired_comparison(
        [row("shared"), row("retrieval-only")],
        [row("shared"), row("no-retrieval-only", drafted=False)],
    )
    out = capsys.readouterr().out
    assert "Shared drafted trips: 1" in out
    assert "| shared |" in out
    assert "retrieval-only" not in out


def test_distinct_areas_exclude_city_name_fallback():
    days = [{"day": 1, "stops": [
        {"area": "Jaipur"}, {"area": "Amer"}, {"area": "jaipur"}, {"area": ""},
    ]}]
    assert eval_trips._distinct_areas_per_day(days, "Jaipur") == [1]


def test_stop_areas_exclude_city_name_fallback_in_records():
    state = _state(stops=[
        {"name": "City fallback", "area": "Jaipur", "est_cost_inr": 1, "unverified": False},
        {"name": "Real area", "area": "Amer", "est_cost_inr": 1, "unverified": False},
    ])
    row = eval_trips._record({"id": "areas", **state["request"]}, state, 1.0, 0)
    assert row["distinct_areas_per_day"] == [1, 0]


def test_llm_eval_path_uses_candidate_mode_and_records_candidate_ids():
    passage = {"text": "Amber Fort is a historic fort.", "section": "See",
               "source_name": "Guide", "source_url": "https://example.test/guide"}
    costs = {"complete": True, "meal_budget": 100, "meal_mid": 100,
             "local_transport_per_day": 50, "typical_entry_fee_low": 10,
             "typical_entry_fee_high": 20, "stay_budget_per_night": 500,
             "stay_mid_per_night": 500}
    candidates = [
        {"id": index, "name": f"Candidate {index}", "kind": "sight" if index < 3 else "activity",
         "description": f"Candidate {index} has a distinct visitor description.",
         "excerpt": f"Candidate {index} has a distinct visitor description.",
         "area": "Jaipur", "passage_id": 1,
         "source": {"source_name": "Guide", "source_url": "https://example.test/guide", "section": "See"}}
        for index in range(1, 7)
    ]
    answer = json.dumps({"days": [{"day": 1, "stops": [
        {"candidate_id": 1, "outdoor": False, "notes": "Note."},
        {"candidate_id": 2, "outdoor": True, "notes": "Note."},
        {"candidate_id": 3, "outdoor": None, "notes": "Note."},
    ]}], "assumptions": []})
    prompts = []

    def fake_ask(prompt, **kwargs):
        prompts.append(prompt)
        return answer

    spec = {"id": "candidate-eval", "destination": "Jaipur", "days": 1,
            "budget": 100000, "interests": ["history"], "style": "relaxed"}
    with patch("backend.app.graph.nodes.retrieve", return_value=[passage]), \
         patch("backend.app.graph.nodes.retrieve_baseline_passages", return_value=[]), \
         patch("backend.app.graph.nodes.retrieve_candidate_passages", return_value=[]), \
         patch("backend.app.graph.nodes.build_candidate_pool", return_value=candidates), \
         patch("backend.app.graph.nodes.load_costs", return_value=costs), \
         patch("backend.app.graph.nodes.get_weather", return_value={"available": False, "reason": "No start date", "days": []}), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("backend.app.graph.nodes.ask", side_effect=fake_ask), \
         patch("backend.app.tools.httpx.get", side_effect=AssertionError("unexpected HTTP call")):
        state, _ = eval_trips._plan_one(spec, False, False)

    assert state["draft"]["days"][0]["stops"]
    assert all(stop.get("candidate_id") in {1, 2, 3} for stop in state["draft"]["days"][0]["stops"])
    assert all(stop.get("kind") for stop in state["draft"]["days"][0]["stops"])
    assert "Numbered place candidates:" in prompts[0]
    row = eval_trips._record(spec, state, 0.1, 1, "llm")
    assert row["candidate_stop_rate"] == 1.0
    assert row["candidate_ids"] == [1, 2, 3]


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


def test_infeasible_budget_is_recorded_separately_and_excluded_from_pass_rates():
    state = _state()
    state["draft"] = None
    state["checks"] = []
    state["budget_infeasible"] = {
        "minimum_budget_inr": 1300.0,
        "notice": "This budget is below the estimated minimum of INR 1,300 for 2 days.",
    }
    row = eval_trips._record({"id": "cheap", **state["request"]}, state, 0.2, 0)
    assert row["status"] == "infeasible_budget"
    assert row["minimum_budget_inr"] == 1300.0
    summary = eval_trips.summarize([row, {
        "status": "planned", "all_checks_passed": True, "revisions": 0,
        "unverified_stops": 0, "stops_per_day": [1], "seconds": 1.0,
    }])
    assert summary["infeasible_budget"] == 1
    assert summary["drafted_trips"] == 1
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


def test_parser_supports_evaluation_controls():
    parser = eval_trips.build_parser()
    defaults = parser.parse_args([])
    assert defaults.max_trips is None
    assert defaults.only is None
    assert defaults.pause_seconds == 0.0
    assert defaults.resume is True
    args = parser.parse_args(["--max-trips", "3", "--only", "a,b", "--pause-seconds", "1.5", "--no-resume"])
    assert args.max_trips == 3
    assert args.only == "a,b"
    assert args.pause_seconds == 1.5
    assert args.resume is False
    assert parser.parse_args(["--resume"]).resume is True


def test_select_trips_filters_by_only_and_caps_count():
    trips = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert eval_trips.select_trips(trips, "c,a", None) == [{"id": "a"}, {"id": "c"}]
    assert eval_trips.select_trips(trips, None, 2) == [{"id": "a"}, {"id": "b"}]
    assert eval_trips.select_trips(trips, "b", 1) == [{"id": "b"}]
    assert eval_trips.select_trips(trips, None, None) == trips


def test_pause_seconds_sleeps_between_trips_not_after_last(tmp_path):
    trips = [{"id": f"trip-{index}"} for index in range(3)]
    sleeps = []
    eval_trips.evaluate(
        trips, "offline", False, tmp_path / "results_rules.json",
        planner=lambda trip, offline, no_retrieval: (_state(), 0.1),
        pause_seconds=2.5, sleep=sleeps.append, resume=False,
    )
    assert sleeps == [2.5, 2.5]


def test_resume_false_reruns_every_trip(tmp_path):
    path = tmp_path / "results_rules.json"
    trips = [{"id": "trip-0"}, {"id": "trip-1"}]
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (_state(), 0.1),
    )
    skipped = []
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, *args: (skipped.append(trip["id"]) or (_state(), 0.1)),
    )
    assert skipped == []
    rerun = []
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, *args: (rerun.append(trip["id"]) or (_state(), 0.1)),
        resume=False,
    )
    assert rerun == ["trip-0", "trip-1"]


def test_report_prints_token_totals_and_live_estimate(capsys, monkeypatch):
    monkeypatch.setenv("DAILY_TOKEN_BUDGET", "100000")
    rows = [{
        "id": "trip", "status": "planned", "unresolved": [],
        "checks": {name: True for name in eval_trips.REQUIRED_CHECKS},
        "checks_passed_rate": 1.0, "all_checks_passed": True, "revisions": 0,
        "unverified_stops": 0, "unsupported_stops": 0, "unsupported_stop_rate": 0.0,
        "stops_per_day": [1], "seconds": 1.0, "real_model_calls": 2,
        "estimate_inr": 100, "budget_inr": 200, "interest_coverage": 0.5,
        "distinct_areas_per_day": [1], "duplicate_stops": 0, "stops_without_kind": 0,
        "prompt_tokens": 4000, "completion_tokens": 1000,
    }]
    eval_trips._print_report(rows, False, mode="live", total_trips=1)
    output = capsys.readouterr().out
    assert "Total tokens (provider-reported): 5000" in output
    assert "Mean tokens per drafted trip: 5000" in output
    assert "about 5000 tokens per trip; 20 trips fit in the daily token budget" in output


def test_main_honours_trip_selection_and_reports_tokens(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(eval_trips, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(eval_trips, "PROJECT_ROOT", tmp_path)
    chosen = []

    def fake_invoke(state):
        chosen.append(state["request"]["destination"])
        return {"draft": None}

    monkeypatch.setattr(eval_trips, "planning_graph", SimpleNamespace(invoke=fake_invoke))
    trips_path = tmp_path / "trips.json"
    trips_path.write_text(json.dumps([
        {"id": "trip-a", "destination": "Jaipur", "days": 1, "budget": 5000, "interests": [], "style": "relaxed"},
        {"id": "trip-b", "destination": "Goa", "days": 1, "budget": 5000, "interests": [], "style": "relaxed"},
        {"id": "trip-c", "destination": "Chennai", "days": 1, "budget": 5000, "interests": [], "style": "relaxed"},
    ]), encoding="utf-8")
    monkeypatch.setattr(eval_trips, "TRIPS_PATH", trips_path)
    assert eval_trips.main(["--planner", "rules", "--only", "trip-c,trip-a", "--max-trips", "1", "--no-resume"]) == 0
    output = capsys.readouterr().out
    assert chosen == ["Jaipur"]
    assert "Total tokens (provider-reported)" in output
    assert (tmp_path / "results_rules.json").exists()


def test_paired_comparison_lists_only_shared_trips(capsys):
    drafted = {"plan": {"days": []}, "status": "planned"}
    with_retrieval = [
        {"id": "a", **drafted, "checks_passed": 6, "checks_total": 6, "unsupported_stop_rate": 0.0, "total_tokens": 100},
        {"id": "b", **drafted, "checks_passed": 5, "checks_total": 6, "unsupported_stop_rate": 0.5, "total_tokens": 200},
        {"id": "only-retrieval", **drafted, "checks_passed": 6, "checks_total": 6, "unsupported_stop_rate": 0.0, "total_tokens": 50},
    ]
    without_retrieval = [
        {"id": "a", **drafted, "checks_passed": 6, "checks_total": 6, "unsupported_stop_rate": 0.2, "total_tokens": 120},
        {"id": "b", **drafted, "checks_passed": 4, "checks_total": 6, "unsupported_stop_rate": 0.7, "total_tokens": 210},
        {"id": "only-no-retrieval", **drafted, "checks_passed": 6, "checks_total": 6, "unsupported_stop_rate": 0.0, "total_tokens": 80},
    ]
    eval_trips._print_paired_comparison(with_retrieval, without_retrieval)
    output = capsys.readouterr().out
    assert "Shared drafted trips: 2" in output
    assert "| a |" in output and "| b |" in output
    assert "only-retrieval" not in output
    assert "only-no-retrieval" not in output


def test_code_stamp_covers_git_and_settings(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER_ORDER", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("SECONDARY_LLM_MODEL", raising=False)
    base = eval_trips._code_stamp()
    assert ":" in base
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "secondary,primary")
    assert eval_trips._code_stamp() != base
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary,secondary")
    assert eval_trips._code_stamp(no_retrieval=True) != base


def test_saved_rows_for_other_trips_are_preserved_but_not_reported(tmp_path, capsys):
    path = tmp_path / "results_rules.json"
    eval_trips.evaluate(
        [{"id": "other"}, {"id": "a"}, {"id": "b"}], "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (_state(), 0.1), resume=False,
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {row["id"] for row in saved["results"]} == {"other", "a", "b"}
    assert all(row.get("stamp") for row in saved["results"])

    eval_trips.evaluate(
        [{"id": "a"}, {"id": "b"}], "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (_state(), 0.1),
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {row["id"] for row in saved["results"]} == {"other", "a", "b"}
    reported = [row for row in saved["results"] if row["id"] in {"a", "b"}]
    eval_trips._print_report(
        reported, False, mode="offline", total_trips=2,
        selected_ids={"a", "b"}, omitted_rows=1,
    )
    output = capsys.readouterr().out
    assert "Saved rows left out of this report: 1" in output
    assert "Trips without a draft: 0 of 2" in output
    assert "| other |" not in output


def test_stale_stamp_rows_are_rerun_and_fresh_ignores_selected_rows(tmp_path, capsys, monkeypatch):
    path = tmp_path / "results_rules.json"
    trips = [{"id": "a"}]
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (_state(), 0.1), resume=False,
    )
    monkeypatch.setattr(eval_trips, "_code_stamp", lambda **kwargs: "newcode:000000000000")
    calls = []
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (calls.append(trip["id"]) or (_state(), 0.1)),
    )
    assert calls == ["a"]
    assert "1 rows came from older code and were re-run" in capsys.readouterr().out

    calls.clear()
    eval_trips.evaluate(
        trips, "offline", False, path,
        planner=lambda trip, offline, no_retrieval: (calls.append(trip["id"]) or (_state(), 0.1)),
        fresh=True,
    )
    assert calls == ["a"]
    assert "Fresh run: ignored 1 saved rows for selected trips." in capsys.readouterr().out


def test_parser_supports_fresh_and_no_query_ranking():
    parser = eval_trips.build_parser()
    args = parser.parse_args(["--fresh", "--no-query-ranking"])
    assert args.fresh is True
    assert args.no_query_ranking is True
    assert args.no_retrieval is False
    with pytest.raises(SystemExit):
        parser.parse_args(["--no-retrieval", "--no-query-ranking"])


def test_true_no_retrieval_sends_no_passages_or_candidates_to_prompt():
    costs = {"complete": True, "meal_budget": 100, "meal_mid": 100,
             "local_transport_per_day": 50, "typical_entry_fee_low": 10,
             "typical_entry_fee_high": 20, "stay_budget_per_night": 500,
             "stay_mid_per_night": 500}
    answer = json.dumps({"days": [{"day": 1, "stops": [
        {"name": "Hill Museum", "area": "Old Town", "kind": "sight", "outdoor": False, "notes": "Note."},
    ]}], "assumptions": []})
    prompts = []
    pool_calls = []

    def fake_ask(prompt, **kwargs):
        prompts.append(prompt)
        return answer

    def fake_pool(*args, **kwargs):
        pool_calls.append(args)
        return []

    spec = {"id": "bare", "destination": "Jaipur", "days": 1,
            "budget": 100000, "interests": ["history"], "style": "relaxed"}
    with patch("backend.app.graph.nodes.load_costs", return_value=costs), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("backend.app.graph.nodes.ask", side_effect=fake_ask), \
         patch("backend.app.graph.nodes.build_candidate_pool", side_effect=fake_pool), \
         patch("backend.app.tools.httpx.get", side_effect=AssertionError("unexpected HTTP call")):
        state, _ = eval_trips._plan_one(spec, False, True)

    assert pool_calls and pool_calls[0][0] == [] and pool_calls[0][1] == [] and pool_calls[0][2] == []
    assert state["passages"] == [] and state["candidates"] == []
    assert "Numbered place candidates" not in prompts[0]
    assert "Hill Museum" not in prompts[0]
    stop = state["draft"]["days"][0]["stops"][0]
    assert stop["unverified"] is True and stop["sources"] == []


def test_resolve_trip_supports_start_offset_days():
    spec = {
        "id": "offset", "destination": "Jaipur", "days": 1, "budget": 5000,
        "interests": ["history"], "style": "relaxed",
        "start_offset_days": 4, "start_date_offset_days": 9,
        "avoid": [], "with_children": True,
    }
    request = eval_trips._resolve_trip(spec, today=date(2026, 1, 1))
    assert request["start_date"] == "2026-01-05"
    assert request["with_children"] is True
    assert "start_offset_days" not in request
    assert "start_date_offset_days" not in request


def test_trips_suffix_uses_fixture_name():
    assert eval_trips._trips_suffix(Path("eval/trips.json")) == ""
    assert eval_trips._trips_suffix(Path("eval/trips_stress.json")) == "_trips_stress"
    assert eval_trips._trips_suffix(Path("eval/custom set.json")) == "_custom_set"


def test_parser_accepts_trips_path():
    parser = eval_trips.build_parser()
    assert parser.parse_args([]).trips == eval_trips.TRIPS_PATH
    args = parser.parse_args(["--trips", "eval/trips_stress.json"])
    assert args.trips == Path("eval/trips_stress.json")


def test_main_writes_suffixed_results_and_prints_trips_file(monkeypatch, tmp_path, capsys):
    eval_dir = tmp_path / "eval"
    eval_dir.mkdir()
    trips_path = eval_dir / "trips_stress.json"
    trips_path.write_text(json.dumps([{
        "id": "stress-1", "destination": "Jaipur", "days": 1, "budget": 5000,
        "interests": ["history"], "style": "relaxed", "start_offset_days": 2,
    }]), encoding="utf-8")
    monkeypatch.setattr(eval_trips, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(eval_trips, "RESULTS_DIR", eval_dir)
    seen = []

    def fake_invoke(state):
        seen.append(state["request"])
        return {"draft": None}

    monkeypatch.setattr(eval_trips, "planning_graph", SimpleNamespace(invoke=fake_invoke))
    assert eval_trips.main([
        "--planner", "rules", "--trips", str(trips_path), "--no-resume",
    ]) == 0
    output = capsys.readouterr().out
    assert "Trips file: eval/trips_stress.json" in output
    assert (eval_dir / "results_rules_trips_stress.json").exists()
    assert seen[0]["start_date"] is not None


def test_no_query_ranking_keeps_baseline_candidates_but_skips_query_passages():
    costs = {"complete": True, "meal_budget": 100, "meal_mid": 100,
             "local_transport_per_day": 50, "typical_entry_fee_low": 10,
             "typical_entry_fee_high": 20, "stay_budget_per_night": 500,
             "stay_mid_per_night": 500}
    baseline = {"text": "Baseline Fort text.", "section": "See",
                "source_name": "Guide", "source_url": "https://example.test/guide", "score": 0.0}
    candidate_passage = {"text": "Candidate Garden text.", "section": "See",
                         "source_name": "Guide", "source_url": "https://example.test/guide", "score": 0.0}
    candidates = [
        {"id": index, "name": f"Baseline Place {index}", "kind": "sight",
         "description": f"Baseline Place {index} description.", "excerpt": f"Baseline Place {index} excerpt.",
         "area": "Jaipur", "passage_id": 1,
         "source": {"source_name": "Guide", "source_url": "https://example.test/guide", "section": "See"}}
        for index in range(1, 7)
    ]
    answer = json.dumps({"days": [{"day": 1, "stops": [
        {"candidate_id": 1, "outdoor": False, "notes": "Note."},
    ]}], "assumptions": []})
    prompts = []
    pool_calls = []

    def fake_ask(prompt, **kwargs):
        prompts.append(prompt)
        return answer

    def fake_pool(interest_passages, baseline_passages, all_passages, city, interests, **kwargs):
        pool_calls.append((interest_passages, baseline_passages, all_passages))
        return candidates

    spec = {"id": "ranked-off", "destination": "Jaipur", "days": 1,
            "budget": 100000, "interests": ["history"], "style": "relaxed"}
    with patch("backend.app.graph.nodes.INDEX_DIR", Path(tempfile.gettempdir())), \
         patch("backend.app.graph.nodes.retrieve_baseline_passages", return_value=[baseline]), \
         patch("backend.app.graph.nodes.retrieve_candidate_passages", return_value=[candidate_passage]), \
         patch("backend.app.graph.nodes.build_candidate_pool", side_effect=fake_pool), \
         patch("backend.app.graph.nodes.load_costs", return_value=costs), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("backend.app.graph.nodes.ask", side_effect=fake_ask), \
         patch("backend.app.tools.httpx.get", side_effect=AssertionError("unexpected HTTP call")):
        state, _ = eval_trips._plan_one(spec, False, False, True)

    assert state["passages"] == [baseline]
    assert pool_calls[0][0] == []
    assert pool_calls[0][1] == [baseline]
    assert pool_calls[0][2] == [baseline, candidate_passage]
    assert "Numbered place candidates" in prompts[0]
    assert "Baseline Place 1" in prompts[0]


def test_record_reports_real_area_coverage():
    state = _state(stops=[
        {"name": "City fallback", "area": "Jaipur", "est_cost_inr": 1, "unverified": False},
        {"name": "Real area", "area": "Amer", "est_cost_inr": 1, "unverified": False},
        {"name": "Blank area", "area": "", "est_cost_inr": 1, "unverified": False},
        {"name": "Case fallback", "area": "jaipur", "est_cost_inr": 1, "unverified": False},
    ])
    row = eval_trips._record({"id": "areas", **state["request"]}, state, 1.0, 0)
    assert row["real_area_stops"] == 1
    assert row["real_area_stop_rate"] == 0.25
    assert row["distinct_areas_per_day"] == [1, 0]


def test_parser_supports_critic_setting():
    parser = eval_trips.build_parser()
    assert parser.parse_args([]).critic == "off"
    assert parser.parse_args(["--critic", "rules"]).critic == "rules"
    assert parser.parse_args(["--critic", "llm"]).critic == "llm"
    with pytest.raises(SystemExit):
        parser.parse_args(["--critic", "sometimes"])


def test_record_reports_stop_kind_variety_and_critic_swaps():
    state = _state(stops=[
        {"name": "Fort", "kind": "sight", "est_cost_inr": 1},
        {"name": "Cafe", "kind": "food", "est_cost_inr": 1},
        {"name": "Second fort", "kind": "sight", "est_cost_inr": 1},
    ])
    state["critic_setting"] = "rules"
    state["critic_review"] = {
        "setting": "rules",
        "applied": [{"remove": 3, "add": 5}],
        "rejected": [{"remove": 1, "add": 4}, {"remove": 2, "add": 6}],
    }
    row = eval_trips._record({"id": "critic", **state["request"]}, state, 1.0, 0)
    assert row["critic"] == "rules"
    assert row["stop_kind_variety"] == 2 / 3
    assert row["swaps_applied"] == 1
    assert row["swaps_rejected"] == 2
    summary = eval_trips.summarize([row])
    assert summary["swaps_applied"] == 1
    assert summary["swaps_rejected"] == 2
    assert summary["mean_swaps_applied_per_plan"] == 1.0
    assert summary["mean_swaps_rejected_per_plan"] == 2.0
    assert summary["stop_kind_variety"] == 2 / 3


def test_record_critic_defaults_to_off_without_a_review():
    state = _state()
    row = eval_trips._record({"id": "plain", **state["request"]}, state, 1.0, 0)
    assert row["critic"] == "off"
    assert row["swaps_applied"] == 0
    assert row["swaps_rejected"] == 0


def test_critic_comparison_reports_metrics_and_names_a_clear_winner(capsys):
    def row(trip_id, variety, applied):
        return {
            "id": trip_id, "status": "planned", "plan": {"days": [{"day": 1, "stops": [
                {"name": "Stop", "area": "Amer", "kind": "sight"},
            ]}]},
            "destination": "Jaipur", "all_checks_passed": True, "revisions": 0,
            "unverified_stops": 0, "stops_per_day": [1], "seconds": 1.0,
            "real_model_calls": 0, "checks": {"budget": True}, "checks_passed_rate": 1.0,
            "interest_coverage": 0.0, "distinct_areas_per_day": [1],
            "estimate_budget_ratio": 0.5, "duplicate_stops": 0, "stops_without_kind": 0,
            "stop_kind_variety": variety, "swaps_applied": applied, "swaps_rejected": 0,
        }

    eval_trips._print_critic_comparison({
        "off": [row("trip", 0.2, 0)],
        "rules": [row("trip", 0.9, 1)],
    })
    output = capsys.readouterr().out
    assert "Critic comparison" in output
    assert "Shared drafted trips: 1" in output
    assert "| Metric | off | rules | Clearly better |" in output
    assert "Stop kind variety" in output
    assert "Swaps applied per plan" in output
    assert "not scored" in output
    assert "biased toward the rules setting" in output


def test_critic_comparison_skips_when_only_one_setting_has_results(capsys):
    eval_trips._print_critic_comparison({
        "off": [{
            "id": "solo", "status": "planned", "plan": {"days": [{"day": 1, "stops": []}]},
            "all_checks_passed": True, "revisions": 0, "unverified_stops": 0,
            "stops_per_day": [0], "seconds": 1.0,
        }],
    })
    output = capsys.readouterr().out
    assert "Critic comparison" in output
    assert "comparison skipped" in output


def test_area_winner_requires_80_percent_real_area_coverage(capsys):
    def row(trip_id, areas):
        return {
            "id": trip_id, "status": "planned", "plan": {"days": [{"day": 1, "stops": [
                {"name": f"Stop {index}", "area": area} for index, area in enumerate(areas)
            ]}]},
            "destination": "Jaipur", "all_checks_passed": True, "revisions": 0,
            "unverified_stops": 0, "unsupported_stops": 0, "stops_per_day": [len(areas)],
            "seconds": 1.0, "real_model_calls": 0, "checks": {"budget": True},
            "checks_passed_rate": 1.0, "interest_coverage": 0.0,
            "distinct_areas_per_day": [len(set(areas))], "estimate_budget_ratio": 0.5,
            "duplicate_stops": 0, "stops_without_kind": 0,
        }

    eval_trips._print_comparison(
        [row("trip", ["Amer", "Amer"])],
        [row("trip", ["Jaipur", "Jaipur"])],
    )
    output = capsys.readouterr().out
    assert "Stops with a real area" in output
    assert "Distinct real areas per day" in output
    assert "Area winner not marked" in output
    assert "below 80%" in output

