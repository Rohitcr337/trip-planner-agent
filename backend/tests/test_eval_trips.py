import json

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
        "all_checks_passed": True, "revisions": 0, "unverified_stops": 1,
        "stops_per_day": [2, 0], "seconds": 2.0,
    }
    second = {
        "all_checks_passed": True, "revisions": 1, "unverified_stops": 0,
        "stops_per_day": [1], "seconds": 4.0,
    }
    assert eval_trips.summarize([first, second]) == {
        "trips": 2,
        "first_draft_pass_rate": 0.5,
        "pass_after_revision_rate": 0.5,
        "mean_revisions": 0.5,
        "unverified_stop_rate": 1 / 3,
        "empty_days": 1,
        "mean_seconds": 3.0,
    }


def test_live_stops_at_cap_and_resumes_by_skipping_saved_trips(tmp_path):
    trips = [{"id": f"trip-{index}"} for index in range(3)]
    count = {"value": 14}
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
    assert json.loads(output_path.read_text())["stopped_at_daily_cap"] is True

    count["value"] = 0
    seen.clear()
    resumed, stopped = eval_trips.evaluate(
        trips, "live", False, output_path, planner=planner,
        quota_count=lambda: count["value"],
    )
    assert stopped is False
    assert seen == ["trip-1", "trip-2"]
    assert [row["id"] for row in resumed] == ["trip-0", "trip-1", "trip-2"]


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
    assert parser.parse_args([]).live is False
    assert parser.parse_args(["--offline"]).offline is True
    live = parser.parse_args(["--live", "--no-retrieval"])
    assert live.live is True
    assert live.no_retrieval is True


def test_no_retrieval_flag_is_passed_to_planner(tmp_path):
    seen = []

    def planner(trip, offline, no_retrieval):
        seen.append((offline, no_retrieval))
        return _state(), 0.1

    eval_trips.evaluate(
        [{"id": "test"}], "offline", True, tmp_path / "out.json", planner=planner,
    )
    assert seen == [(True, True)]

