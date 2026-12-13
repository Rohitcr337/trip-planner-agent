import subprocess
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts.run_trip import build_parser, run_trip, _print_critic

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUN_SCRIPT = PROJECT_ROOT / "scripts" / "run_trip.py"


PASSAGE = {
    "text": "- **Amber Fort** &mdash; a historic fort standing above Amer with old stone walls. - Jaigarh Fort — a hilltop fort offering broad views over the Pink City of Jaipur.",
    "section": "See",
    "source_name": "Jaipur Guide",
    "source_url": "https://example.test/jaipur",
}
COSTS = {
    "complete": True, "meal_budget": 100, "meal_mid": 100,
    "local_transport_per_day": 50, "typical_entry_fee_low": 10,
    "typical_entry_fee_high": 20, "stay_budget_per_night": 500,
    "stay_mid_per_night": 500,
}


def test_arguments_default_to_offline_and_parse_trip_options():
    args = build_parser().parse_args([
        "--city", "Jaipur", "--days", "2", "--budget", "5000",
        "--interests", "history, food", "--style", "packed", "--start-date", "2026-12-01",
    ])
    assert args.offline is True
    assert args.planner == "rules"
    assert args.city == "Jaipur"
    assert args.days == 2
    assert args.interests == "history, food"
    assert args.style == "packed"
    assert args.start_date == "2026-12-01"
    assert args.debug_save is False
    assert args.no_cache is False
    assert args.critic == "off"


def test_critic_flag_accepts_each_setting_and_rejects_unknown():
    parser = build_parser()
    for setting in ("off", "rules", "llm"):
        args = parser.parse_args([
            "--city", "Jaipur", "--days", "1", "--budget", "5000",
            "--interests", "history", "--critic", setting,
        ])
        assert args.critic == setting
    with pytest.raises(SystemExit):
        parser.parse_args([
            "--city", "Jaipur", "--days", "1", "--budget", "5000",
            "--interests", "history", "--critic", "later",
        ])


def test_critic_summary_lines_hide_internals_and_report_swaps():
    lines = []
    _print_critic({
        "setting": "rules", "issues": [{"type": "coverage"}],
        "applied": [{"remove": 2, "add": 5}], "rejected": [],
    }, lines.append)
    assert lines == ["Critic rules: 1 issues, 1 swaps applied, 0 rejected"]

    lines.clear()
    _print_critic({"setting": "off", "applied": [], "rejected": []}, lines.append)
    assert lines == ["Critic: off"]

    lines.clear()
    _print_critic({"setting": "llm", "skipped": "the daily cap was reached"}, lines.append)
    assert lines == ["Critic llm: skipped (the daily cap was reached)"]


def test_llm_planner_requires_explicit_live_mode():
    args = build_parser().parse_args([
        "--city", "Jaipur", "--days", "1", "--budget", "5000",
        "--interests", "history", "--planner", "llm", "--live",
    ])
    assert args.planner == "llm"
    assert args.offline is False


def test_script_help_works_from_another_working_directory(tmp_path):
    result = subprocess.run(
        [sys.executable, str(RUN_SCRIPT), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0
    assert "usage:" in result.stdout.lower()


def test_offline_run_uses_retrieved_stops_and_makes_no_model_or_http_calls():
    args = build_parser().parse_args([
        "--city", "Jaipur", "--days", "1", "--budget", "5000",
        "--interests", "history", "--no-weather",
    ])
    lines = []
    with patch("backend.app.graph.nodes.retrieve", return_value=[PASSAGE]), \
         patch("backend.app.graph.nodes.load_costs", return_value=COSTS), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("backend.app.checks.get_distance", side_effect=AssertionError("unexpected distance call")), \
         patch("backend.app.tools.httpx.get", side_effect=AssertionError("unexpected HTTP call")), \
         patch("scripts.run_trip.real_ask", side_effect=AssertionError("unexpected model call")):
        result = run_trip(args, output=lines.append)

    assert result["draft"]["days"][0]["stops"][0]["name"] == "Amber Fort"
    assert result["draft"]["days"][0]["stops"][0]["kind"] == "sight"
    assert result["draft"]["days"][0]["stops"][0]["sources"][0]["source_name"] == "Jaipur Guide"
    stops = [stop for day in result["draft"]["days"] for stop in day["stops"]]
    assert all(stop["sources"] for stop in stops)
    assert all(0 < len(stop["excerpt"]) <= 200 for stop in stops)
    assert all("passage_text" not in stop for stop in stops)
    assert len({stop["name"] for stop in stops}) == len(stops)
    assert result["revisions"] == 0
    assert all(item["passed"] for item in result["checks"])
    assert "Costs are estimates." in lines
    assert any("Real model calls: 0" in line for line in lines)
    assert any("PASS budget" in line for line in lines)
    assert any(line.startswith("    Excerpt:") for line in lines)
    assert "    Kind: sight" in lines


def test_offline_fake_also_handles_revision_prompts():
    args = build_parser().parse_args([
        "--city", "Goa", "--days", "1", "--budget", "255",
        "--interests", "beach", "--no-weather",
    ])
    lines = []
    with patch("backend.app.graph.nodes.retrieve", return_value=[PASSAGE]), \
         patch("backend.app.graph.nodes.load_costs", return_value=COSTS), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("backend.app.tools.httpx.get", side_effect=AssertionError("unexpected HTTP call")), \
         patch("scripts.run_trip.real_ask", side_effect=AssertionError("unexpected model call")):
        result = run_trip(args, output=lines.append)
    assert result["revisions"] == 3
    assert result["draft"]["days"][0]["stops"][0]["name"] == "Amber Fort"
    assert result["draft"]["days"][0]["stops"][0]["kind"] == "sight"
    assert result["unresolved"]


def test_no_draft_prints_reason_and_debug_save_prints_only_path(tmp_path, monkeypatch):
    args = build_parser().parse_args([
        "--city", "Goa", "--days", "2", "--budget", "5000",
        "--interests", "beach", "--planner", "llm", "--live", "--debug-save",
    ])
    monkeypatch.setattr("scripts.run_trip.PROJECT_ROOT", tmp_path)
    graph_result = {
        "draft": None,
        "candidates": [{"id": 1, "name": "Made-up candidate"}],
        "draft_error": "Gemini timeout (30.00 seconds)",
        "debug_raw_response": "not json",
        "checks": [], "revisions": 0, "unresolved": [],
    }
    lines = []
    with patch("scripts.run_trip.planning_graph", SimpleNamespace(invoke=lambda state: graph_result)), \
         patch("scripts.run_trip.real_ask", side_effect=AssertionError("unexpected model call")):
        run_trip(args, output=lines.append)

    assert "Why: Gemini timeout (30.00 seconds)" in lines
    saved_path = next(line for line in lines if line.startswith("cache/debug/"))
    assert (tmp_path / saved_path).read_text(encoding="utf-8") == "not json"
    candidate_path = next(line for line in lines if line.endswith("_candidates.json"))
    assert json.loads((tmp_path / candidate_path).read_text(encoding="utf-8")) == graph_result["candidates"]
    assert all("not json" not in line for line in lines)


def test_live_runner_uses_structured_request_without_intake_model_call():
    args = build_parser().parse_args([
        "--city", "Jaipur", "--days", "1", "--budget", "5000",
        "--interests", "history", "--planner", "llm", "--live", "--no-weather", "--no-cache",
    ])
    model_response = json.dumps({
        "city": "Jaipur", "total_est_cost_inr": 10, "assumptions": [],
        "days": [{"day": 1, "date": None, "stops": [{
            "name": "Amber Fort", "area": "Amer", "time_slot": "morning",
            "duration_minutes": 90, "est_cost_inr": 10,
            "notes": "Check current details.", "outdoor": False,
            "kind": "sight", "passage_ids": [1],
        }]}],
    })
    output = []
    with patch("backend.app.graph.nodes.retrieve", return_value=[PASSAGE]), \
         patch("backend.app.graph.nodes.load_costs", return_value=COSTS), \
         patch("backend.app.graph.nodes.geocode", return_value=None), \
         patch("scripts.run_trip.real_ask", return_value=model_response) as model:
        result = run_trip(args, output=output.append)

    model.assert_called_once()
    assert "Create a travel itinerary" in model.call_args.args[0]
    assert "Parse the user's trip request" not in model.call_args.args[0]
    assert result["draft"] is not None
    assert any(line.startswith("Provider: gemini ") for line in output)
