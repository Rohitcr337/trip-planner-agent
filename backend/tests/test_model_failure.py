"""Tests for graceful handling of model failures in nodes and evaluation."""
import json
from unittest.mock import patch, MagicMock

import pytest

from backend.app.graph.nodes import revise_node
from backend.app.llm import ModelUnavailableError


REQUEST = {
    "destination": "Jaipur", "days": 1, "budget": 1000,
    "interests": ["history"], "style": "relaxed", "start_date": None,
}


def itinerary(cost=10, name="Amber Fort"):
    names = [name] if cost < 1000 else [name, "Jaigarh Fort", "Hawa Mahal"]
    return json.dumps({
        "city": "Jaipur",
        "days": [{"day": 1, "date": None, "stops": [{
            "name": stop_name, "area": "Amer", "time_slot": "morning",
            "duration_minutes": 120, "est_cost_inr": cost, "notes": "Guide details vary.",
            "outdoor": False, "kind": "sight", "passage_ids": [],
        } for stop_name in names], "weather_note": None}],
        "total_est_cost_inr": 1, "assumptions": ["Estimates only."],
    })


class TestReviseNodeModelFailure:
    """Tests for revise_node handling ModelUnavailableError."""

    def test_model_unavailable_keeps_previous_draft(self):
        """When the model is unavailable, revise_node should keep the previous draft."""
        previous_draft = json.loads(itinerary(5000))
        state = {
            "request": REQUEST, "passages": [], "feedback": ["fix the cost"],
            "draft": previous_draft, "revisions": 0,
        }
        exc = ModelUnavailableError(
            "Both model providers failed; secondary provider request failed (HTTP 429).",
            "Gemini HTTP 429 at /v1beta/models/gemini-1.5-flash:generateContent (0.45 seconds); Secondary (api.groq.com) HTTP 429 at /chat/completions (0.32 seconds)",
        )
        with patch("backend.app.graph.nodes.ask", side_effect=exc):
            result = revise_node(state)

        assert result["draft"] == previous_draft
        assert result["revisions"] == 1
        assert any("Revision unavailable" in note for note in result["feedback"])

    def test_model_unavailable_adds_to_unresolved_when_no_previous_draft(self):
        """When there is no previous draft and model is unavailable, add to unresolved."""
        state = {
            "request": REQUEST, "passages": [], "feedback": ["fix the cost"],
            "draft": None, "revisions": 0, "unresolved": [],
        }
        exc = ModelUnavailableError(
            "Both model providers failed.",
            "Gemini HTTP 429 (0.45 seconds)",
        )
        with patch("backend.app.graph.nodes.ask", side_effect=exc):
            result = revise_node(state)

        assert result["draft"] is None
        assert result["revisions"] == 1
        assert any("Revision unavailable" in note for note in result["feedback"])
        assert any("Revision unavailable" in note for note in result["unresolved"])

    def test_model_unavailable_short_cause_in_feedback(self):
        """The feedback should contain a shortened cause."""
        previous_draft = json.loads(itinerary(5000))
        state = {
            "request": REQUEST, "passages": [], "feedback": [],
            "draft": previous_draft, "revisions": 0,
        }
        exc = ModelUnavailableError(
            "Provider failed.",
            "Gemini HTTP 429 at /v1beta/models/gemini-1.5-flash:generateContent; Secondary HTTP 429 at /chat/completions",
        )
        with patch("backend.app.graph.nodes.ask", side_effect=exc):
            result = revise_node(state)

        assert result["draft"] == previous_draft
        # Should use the first part before semicolon
        assert any("Gemini HTTP 429" in note for note in result["feedback"])


class TestEvaluationModelFailure:
    """Tests for eval_trips.py handling unexpected exceptions."""

    def test_eval_trips_catches_unexpected_exception(self, tmp_path, monkeypatch):
        """Unexpected exceptions during planning should be caught and recorded."""
        from scripts import eval_trips

        trips = [{"id": "test-1", "destination": "Goa", "days": 2, "budget": 5000, "interests": ["beach"], "style": "relaxed"}]
        output_path = tmp_path / "results_test.json"

        def failing_planner(spec, offline, no_retrieval):
            raise RuntimeError("Unexpected error during planning")

        results, stopped = eval_trips.evaluate(
            trips, "live", False, output_path,
            planner=failing_planner,
            planner_name="llm",
        )

        assert len(results) == 1
        assert results[0]["status"] == "error"
        assert "Unexpected error during planning" in results[0]["cause"]
        assert not stopped

    def test_eval_trips_records_model_failure_status(self, tmp_path, monkeypatch):
        """Provider failures should be recorded with model_failure status."""
        from scripts import eval_trips

        trips = [{"id": "test-2", "destination": "Goa", "days": 2, "budget": 5000, "interests": ["beach"], "style": "relaxed"}]
        output_path = tmp_path / "results_test.json"

        def failing_planner(spec, offline, no_retrieval):
            state = {
                "request": eval_trips._resolve_trip(spec),
                "draft": None,
                "draft_error": "Secondary provider quota reached (HTTP 429) at /chat/completions. Retry delay: 19s.",
                "draft_failure_type": "provider",
                "checks": [],
                "revisions": 0,
                "unresolved": [],
            }
            return state, 1.5

        results, stopped = eval_trips.evaluate(
            trips, "live", False, output_path,
            planner=failing_planner,
            planner_name="llm",
        )

        assert len(results) == 1
        assert results[0]["status"] == "model_failure"
        assert "HTTP 429" in results[0]["cause"]

    def test_eval_trips_continues_after_failure(self, tmp_path, monkeypatch):
        """Evaluation should continue after a failure."""
        from scripts import eval_trips

        trips = [
            {"id": "trip-1", "destination": "Goa", "days": 2, "budget": 5000, "interests": ["beach"], "style": "relaxed"},
            {"id": "trip-2", "destination": "Jaipur", "days": 2, "budget": 5000, "interests": ["history"], "style": "relaxed"},
        ]
        output_path = tmp_path / "results_test.json"

        call_count = 0

        def mixed_planner(spec, offline, no_retrieval):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("Failed on first trip")
            state = {
                "request": eval_trips._resolve_trip(spec),
                "draft": {"city": spec["destination"], "days": [], "total_est_cost_inr": 0, "assumptions": []},
                "checks": [{"name": "budget", "passed": True, "reason": "OK"}],
                "revisions": 0,
                "unresolved": [],
            }
            return state, 2.0

        results, stopped = eval_trips.evaluate(
            trips, "live", False, output_path,
            planner=mixed_planner,
            planner_name="llm",
        )

        assert len(results) == 2
        assert results[0]["status"] == "error"
        assert results[0]["id"] == "trip-1"
        assert results[1]["id"] == "trip-2"

    def test_eval_trips_saves_partial_results(self, tmp_path, monkeypatch):
        """Partial results should be saved after each trip."""
        from scripts import eval_trips

        trips = [
            {"id": "trip-1", "destination": "Goa", "days": 2, "budget": 5000, "interests": ["beach"], "style": "relaxed"},
            {"id": "trip-2", "destination": "Jaipur", "days": 2, "budget": 5000, "interests": ["history"], "style": "relaxed"},
        ]
        output_path = tmp_path / "results_test.json"

        call_count = 0

        def failing_planner(spec, offline, no_retrieval):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("Failed")
            state = {
                "request": eval_trips._resolve_trip(spec),
                "draft": {"city": spec["destination"], "days": [], "total_est_cost_inr": 0, "assumptions": []},
                "checks": [],
                "revisions": 0,
                "unresolved": [],
            }
            return state, 1.0

        results, _ = eval_trips.evaluate(
            trips, "live", False, output_path,
            planner=failing_planner,
            planner_name="llm",
        )

        # Verify results were saved (partial file for live mode when not all drafted)
        partial_path = tmp_path / "results_test_partial.json"
        assert partial_path.exists()
        saved = json.loads(partial_path.read_text(encoding="utf-8"))
        assert len(saved["results"]) == 2
