import json

import pytest

from backend.app.query_expansions import INTEREST_SUGGESTIONS, expand_query
from scripts import build_expansions, eval_retrieval


def _generated_terms():
    return {interest: [f"{interest} term {index}" for index in range(8)] for interest in INTEREST_SUGGESTIONS}


def test_expand_query_appends_saved_terms_for_city_and_interest(tmp_path):
    path = tmp_path / "expansions.json"
    path.write_text(json.dumps({"cities": {"Jaipur": {"interests": {
        "history": ["heritage site", "fort walls"],
    }}}}), encoding="utf-8")
    assert expand_query(["history"], "Jaipur", path) == "history heritage site fort walls"
    assert expand_query(["history"], "Goa", path) == "history"


def test_expand_query_is_unchanged_when_saved_file_is_missing(tmp_path):
    assert expand_query(["nightlife", "beaches"], "Goa", tmp_path / "absent.json") == "nightlife beaches"


def test_generation_makes_one_mocked_call_per_city_and_saves_validated_content(tmp_path, monkeypatch):
    prompt_names = []
    monkeypatch.setattr(build_expansions, "retrieve_baseline_passages", lambda city: [
        {"text": f"{city} guide passage", "section": "See", "source_name": "Guide", "source_url": ""},
    ])
    monkeypatch.setattr(build_expansions, "build_candidate_pool", lambda *args: [{"name": "Sample Place"}])

    def mocked_ask(prompt, **options):
        prompt_names.append((prompt, options.get("json_mode")))
        return json.dumps(_generated_terms())

    path = tmp_path / "data" / "interest_expansions.json"
    result = build_expansions.generate(path, ask_fn=mocked_ask)
    assert len(prompt_names) == 3
    assert all(json_mode and "<INPUT_DATA>" in prompt and "Sample Place" in prompt for prompt, json_mode in prompt_names)
    assert set(result["cities"]) == {"Jaipur", "Chennai", "Goa"}
    assert json.loads(path.read_text(encoding="utf-8")) == result
    assert result["_generated"]["generator"] == "scripts/build_expansions.py"
    assert "generated content" in result["_generated"]["note"]


def test_generation_rejects_too_few_clean_terms_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(build_expansions, "retrieve_baseline_passages", lambda city: [])
    monkeypatch.setattr(build_expansions, "build_candidate_pool", lambda *args: [])
    short = json.dumps({interest: ["a", "bb", "valid"] for interest in INTEREST_SUGGESTIONS})
    path = tmp_path / "expansions.json"
    with pytest.raises(ValueError, match="8 to 12 usable terms"):
        build_expansions.generate(path, ask_fn=lambda *args, **kwargs: short)
    assert not path.exists()


def test_eval_retrieval_expand_flag_expands_queries(tmp_path, monkeypatch, capsys):
    cases = [{"city": "Goa", "query": "beaches", "expected_snippet": "expected"}]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    expanded = []
    monkeypatch.setattr(eval_retrieval, "expand_query", lambda interests, city: expanded.append((interests, city)) or "beaches coast")
    monkeypatch.setattr(eval_retrieval, "retrieve", lambda city, query, k: [{"text": "expected guide text"}])
    eval_retrieval.main(str(path), expand=True)
    assert expanded == [(["beaches"], "Goa")]
    assert "20/20" not in capsys.readouterr().out
