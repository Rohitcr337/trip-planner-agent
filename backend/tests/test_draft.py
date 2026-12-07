import json
from unittest.mock import patch

from backend.app.graph.nodes import draft_node, support_check
from backend.app.itinerary import attach_weather, build_draft_prompt
from backend.app.itinerary import MAX_PROMPT_PASSAGE_CHARS, kind_from_section


def _state(**overrides):
    state = {
        "user_input": {},
        "request": {
            "destination": "Jaipur",
            "days": 1,
            "budget": 5000,
            "interests": ["history"],
            "style": "relaxed",
            "start_date": None,
        },
        "passages": [
            {
                "text": "Amber Fort is a historic fort.",
                "section": "See",
                "source_name": "Made-up guide",
                "source_url": "https://example.test/guide",
            }
        ],
        "live_data": {
            "weather": {
                "available": False,
                "reason": "No start date provided.",
                "days": [],
            },
            "costs": {
                "meal_budget": 350,
                "meal_mid": 400,
                "local_transport_per_day": 300,
                "typical_entry_fee_low": 100,
                "typical_entry_fee_high": 300,
                "stay_budget_per_night": 1000,
                "stay_mid_per_night": 1200,
                "complete": True,
            },
        },
        "draft": None,
        "feedback": [],
        "revisions": 0,
        "checks": [],
        "unresolved": [],
        "fake_model": None,
    }
    state.update(overrides)
    return state


def _draft_json(passage_ids=None):
    return json.dumps(
        {
            "city": "Jaipur",
            "days": [
                {
                    "day": 1,
                    "date": None,
                    "stops": [
                        {
                            "name": "Amber Fort",
                            "area": "Amer",
                            "time_slot": "morning",
                            "duration_minutes": 120,
                            "est_cost_inr": 500,
                            "notes": "Check current details.",
                            "outdoor": True,
                            "kind": "food",
                            "passage_ids": passage_ids if passage_ids is not None else [1],
                            "passage_text": "whole passage must not be returned",
                            "excerpt": "model output is replaced by passage evidence",
                        }
                    ],
                    "weather_note": None,
                }
            ],
            "total_est_cost_inr": 500,
            "assumptions": ["Costs are estimates."],
        }
    )


def test_draft_node_validates_and_fills_sources():
    with patch("backend.app.graph.nodes.ask", return_value=_draft_json()):
        result = draft_node(_state())

    stop = result["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == [1]
    assert stop["sources"] == [
        {
            "source_name": "Made-up guide",
            "source_url": "https://example.test/guide",
            "section": "See",
        }
    ]
    assert stop["unverified"] is False
    assert stop["outdoor"] is True
    assert stop["kind"] == "sight"
    assert stop["excerpt"] == "Amber Fort is a historic fort."
    assert "passage_text" not in stop


def _support_answer(name, passage_ids):
    return json.dumps({"days": [{"day": 1, "stops": [{
        "name": name, "area": "Jaipur", "kind": "sight", "outdoor": None,
        "passage_ids": passage_ids, "notes": "Note.",
    }]}], "assumptions": []})


def test_unsupported_citation_is_removed_and_stop_becomes_unverified():
    passages = [{**_state()["passages"][0], "text": "Bargaining for water sports is common near the coast."}]
    response = _support_answer("Sunset Beach Relaxation", [1])
    with patch("backend.app.graph.nodes.ask", return_value=response):
        stop = draft_node(_state(passages=passages))["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == []
    assert stop["sources"] == []
    assert stop["excerpt"] == ""
    assert stop["unverified"] is True


def test_unsupported_citation_is_reassigned_to_best_supporting_passage():
    passages = [
        {"text": "Water sports are popular in this area.", "section": "Do", "source_name": "Other", "source_url": "https://example.test/other"},
        {"text": "Amber Fort stands above the town. The Amber Fort is a major historic landmark.", "section": "See", "source_name": "Fort Guide", "source_url": "https://example.test/fort"},
    ]
    with patch("backend.app.graph.nodes.ask", return_value=_support_answer("Amber Fort", [1])):
        stop = draft_node(_state(passages=passages))["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == [2]
    assert stop["sources"][0]["source_name"] == "Fort Guide"
    assert stop["excerpt"] == "Amber Fort stands above the town."
    assert stop["unverified"] is False


def test_support_check_handles_plural_punctuation_and_name_stopwords():
    assert support_check("The Amber Forts!", "Amber Fort is among the historic forts.")
    assert not support_check("Sunset Beach Relaxation", "Bargaining for water sports is common.")


def test_mostly_unsupported_draft_fails_grounding_check():
    from backend.app.checks import check_grounding

    draft = {"days": [{"day": 1, "stops": [
        {"name": "Amber Fort", "unverified": False},
        {"name": "Coast Break", "unverified": True},
        {"name": "Sunset Rest", "unverified": True},
    ]}]}
    result = check_grounding(draft, [{"text": "Amber Fort."}])
    assert not result.passed
    assert "Coast Break" in result.reason and "Sunset Rest" in result.reason
    assert "Prefer places named in the numbered passages" in result.reason


def test_fake_model_path_is_not_rejected_by_support_filter():
    state = _state(fake_model=lambda prompt: _support_answer("Made Up Stop", [1]))
    stop = draft_node(state)["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == [1]
    assert stop["unverified"] is False


def test_invalid_passage_ids_are_reassigned_from_retrieved_evidence():
    with patch(
        "backend.app.graph.nodes.ask",
        return_value=_draft_json([0, 2, -1]),
    ):
        result = draft_node(_state())

    stop = result["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == [1]
    assert stop["sources"][0]["source_name"] == "Made-up guide"
    assert stop["unverified"] is False


def test_no_passages_makes_every_stop_unverified():
    with patch("backend.app.graph.nodes.ask", return_value=_draft_json([1])):
        result = draft_node(_state(passages=[]))

    stop = result["draft"]["days"][0]["stops"][0]
    assert stop["passage_ids"] == []
    assert stop["unverified"] is True


def test_invalid_json_sets_feedback_without_crashing():
    with patch("backend.app.graph.nodes.ask", return_value="not json"):
        result = draft_node(_state())

    assert result["draft"] is None
    assert "Draft could not be created:" in result["feedback"][0]


def test_invalid_json_retains_safe_provider_diagnostic_and_debug_text():
    import backend.app.llm as llm_mod

    def invalid_reply(prompt, **kwargs):
        llm_mod._LAST_CALL_DIAGNOSTICS.set([
            {"provider": "Gemini", "outcome": "success", "seconds": 1.25}
        ])
        llm_mod._LAST_MODEL_TEXT.set("not valid JSON response")
        return "not valid JSON response"

    with patch("backend.app.graph.nodes.ask", side_effect=invalid_reply):
        result = draft_node(_state(debug_save=True))

    assert result["draft"] is None
    assert "Gemini not_json: no JSON object found (1.25 seconds)" in result["draft_error"]
    assert result["debug_raw_response"] == "not valid JSON response"


def test_draft_skips_without_request():
    with patch("backend.app.graph.nodes.ask") as mocked:
        result = draft_node(_state(request=None))

    mocked.assert_not_called()
    assert result["draft"] is None


def test_prompt_contains_request_passages_costs_and_feedback():
    prompt = build_draft_prompt(
        _state(),
        feedback=["reduce the cost"],
        previous_draft={"city": "Jaipur"},
    )

    assert "budget (INR): 5000" in prompt
    assert "number of days: 1" in prompt
    assert '"days":[{"day":1,"stops":[{"name":"Sample Stop"' in prompt
    assert "Costs, time slots, durations, city, dates, and the total estimate are added by the system" in prompt
    assert "1. Amber Fort is a historic fort." in prompt
    assert "reduce the cost" in prompt
    assert "Previous draft" in prompt
    assert "true if the stop is mostly outdoors" in prompt
    assert "kind to sight, activity, food, or null" in prompt
    assert "Name only places or activities that appear in the numbered passages" in prompt
    assert "use each passage's own name for them" in prompt
    assert "Cite the numbered passage that names each stop" in prompt
    assert "leave passage_ids empty for anything not named in a passage" in prompt


def test_prompt_recommends_indoor_stops_on_rainy_days():
    assert "On rainy days in the forecast, prefer indoor stops." in build_draft_prompt(_state())


def _weather_draft(dates):
    return {"days": [{"day": index, "date": day, "weather": {"rainy": True}, "weather_note": "model text"} for index, day in enumerate(dates, 1)]}


def test_weather_is_matched_by_date_and_model_weather_text_is_replaced():
    weather = {"available": True, "days": [
        {"date": "2026-12-02", "temp_max_c": 31, "temp_min_c": 24, "precip_mm": 12, "rainy": True},
        {"date": "2026-12-03", "temp_max_c": 30, "temp_min_c": 23, "precip_mm": 0, "rainy": False},
    ]}
    result = attach_weather(_weather_draft(["2026-12-03", "2026-12-02"]), weather)
    assert result["days"][0]["weather"] == weather["days"][1]
    assert result["days"][0]["weather_note"] == "Dry, 23 to 30 C"
    assert result["days"][1]["weather"] == weather["days"][0]
    assert result["days"][1]["weather_note"] == "Rain likely (12 mm); indoor options preferred"


def test_weather_uses_order_when_dates_are_not_both_available():
    weather = {"available": True, "days": [
        {"date": "2026-12-02", "temp_max_c": 31, "temp_min_c": 24, "precip_mm": 0, "rainy": False},
    ]}
    result = attach_weather(_weather_draft([None]), weather)
    assert result["days"][0]["weather"]["date"] == "2026-12-02"


def test_weather_outside_forecast_window_is_not_assigned():
    weather = {"available": True, "days": [
        {"date": "2026-12-02", "temp_max_c": 31, "temp_min_c": 24, "precip_mm": 0, "rainy": False},
    ]}
    result = attach_weather(_weather_draft(["2026-12-12"]), weather)
    assert result["days"][0]["weather"] is None
    assert result["days"][0]["weather_note"] is None


def test_unavailable_weather_clears_model_supplied_forecast():
    result = attach_weather(_weather_draft(["2026-12-02"]), {"available": False, "reason": "Date is outside the forecast window.", "days": []})
    assert result["days"][0]["weather"] is None
    assert result["days"][0]["weather_note"] is None


def test_prompt_cleans_guide_text_without_changing_passages():
    state = _state(passages=[{
        "text": "1. **Chapora** &mdash; near _North Goa_.\n\nSee &nbsp; the fort.",
        "section": "Beaches",
        "source_name": "Guide",
        "source_url": "https://example.test/guide",
    }])
    prompt = build_draft_prompt(state)
    assert "1. Chapora — near North Goa. See the fort." in prompt
    assert "&mdash;" not in prompt and "&nbsp;" not in prompt
    assert "**" not in prompt and "_North Goa_" not in prompt
    assert state["passages"][0]["text"].startswith("1. **Chapora**")


def test_prompt_includes_places_to_avoid():
    state = _state()
    state["request"]["avoid"] = ["Amber Fort", "Marina Beach"]
    prompt = build_draft_prompt(state)

    assert "Do not include these places: Amber Fort, Marina Beach." in prompt


def test_prompt_reports_unavailable_weather_without_inventing_it():
    prompt = build_draft_prompt(_state())

    assert "Weather unavailable: No start date provided." in prompt
    assert "sunny" not in prompt.lower()


def test_stop_kind_maps_supported_sections_and_leaves_other_sections_unknown():
    assert kind_from_section("See") == "sight"
    assert kind_from_section("DO") == "activity"
    assert kind_from_section("Eat") == "food"
    assert kind_from_section("Drink") == "food"
    assert kind_from_section("Overview") is None


def test_prompt_drops_lowest_ranked_passages_to_respect_character_limit():
    passages = [
        {"text": f"{index}" + ("x" * 2499), "section": "See"}
        for index in range(1, 4)
    ]
    prompt = build_draft_prompt(_state(passages=passages))
    included = [f"{index}" + ("x" * 2499) in prompt for index in range(1, 4)]
    assert included == [True, True, False]
    passage_block = prompt.split("Retrieved passages:\n", 1)[1].split(
        "\n\nWeather summary:", 1
    )[0]
    text_lines = [line for line in passage_block.splitlines() if line.startswith(("1. ", "2. ", "3. "))]
    assert sum(len(line[3:]) for line in text_lines) <= MAX_PROMPT_PASSAGE_CHARS


def test_model_destination_alias_and_omitted_system_fields_are_completed():
    model_answer = {
        "destination": "Wrong City",
        "itinerary": [{
            "day": 1,
            "stops": [{
                "name": "Amber Fort",
                "area": "Amer",
                "kind": "food",
                "outdoor": True,
                "passage_ids": [1],
                "notes": "Check details.",
                "time_slot": "night",
                "duration_minutes": 1,
                "est_cost_inr": 999999,
            }],
        }],
        "assumptions": [],
        "total_est_cost_inr": 999999,
    }
    state = _state(request={**_state()["request"], "start_date": "2026-12-10"})
    with patch("backend.app.graph.nodes.ask", return_value=json.dumps(model_answer)):
        result = draft_node(state)

    draft = result["draft"]
    stop = draft["days"][0]["stops"][0]
    assert draft["city"] == "Jaipur"
    assert draft["days"][0]["date"] == "2026-12-10"
    assert stop["kind"] == "sight"
    assert stop["time_slot"] == "morning"
    assert stop["duration_minutes"] == 90
    assert stop["est_cost_inr"] == 100
    assert draft["total_est_cost_inr"] == 100


def test_model_stop_costs_are_completed_from_table_by_kind():
    answer = {"days": [{"day": 1, "stops": [
        {"name": "Amber Fort", "area": "Amer", "kind": "food", "outdoor": True, "passage_ids": [1], "notes": "Note."},
        {"name": "Sample meal", "area": "Jaipur", "kind": "food", "outdoor": False, "passage_ids": [], "notes": "Note."},
    ]}], "assumptions": []}
    with patch("backend.app.graph.nodes.ask", return_value=json.dumps(answer)):
        draft = draft_node(_state())["draft"]
    stops = draft["days"][0]["stops"]
    assert [stop["est_cost_inr"] for stop in stops] == [100, 350]
    assert [stop["time_slot"] for stop in stops] == ["morning", "afternoon"]
    assert [stop["duration_minutes"] for stop in stops] == [90, 60]


def test_wrong_day_count_reports_wrong_shape_with_expected_and_actual_counts():
    answer = {"days": [], "assumptions": []}
    with patch("backend.app.graph.nodes.ask", return_value=json.dumps(answer)):
        result = draft_node(_state())
    assert result["draft"] is None
    assert "wrong_shape" in result["draft_error"]
    assert "expected 1 days, got 0" in result["draft_error"]


def test_draft_accepts_markdown_fences_and_text_before_json():
    answer = {
        "days": [{"day": 1, "stops": [{
            "name": "Amber Fort", "area": "Amer", "kind": "sight",
            "outdoor": True, "passage_ids": [1], "notes": "Short note.",
        }]}],
        "assumptions": [],
    }
    response = "Here is the plan:\n```json\n" + json.dumps(answer) + "\n```"
    with patch("backend.app.graph.nodes.ask", return_value=response):
        result = draft_node(_state())
    assert result["draft"]["days"][0]["stops"][0]["name"] == "Amber Fort"


def test_truncated_and_wrong_shape_drafts_have_precise_diagnostics():
    with patch("backend.app.graph.nodes.ask", return_value='{"days": ['):
        truncated = draft_node(_state())
    assert "truncated" in truncated["draft_error"]

    malformed_stop = {"days": [{"day": 1, "stops": [{"area": "Amer"}]}], "assumptions": []}
    with patch("backend.app.graph.nodes.ask", return_value=json.dumps(malformed_stop)):
        wrong_shape = draft_node(_state())
    assert "wrong_shape" in wrong_shape["draft_error"]
    assert "missing fields: name, kind, outdoor, passage_ids, notes" in wrong_shape["draft_error"]
