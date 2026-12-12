import json
from pathlib import Path

from backend.app.guide_qa import extractive_answer

CASES_PATH = Path(__file__).with_name("ask_cases.json")


def _keyword_hit(answer: str, keywords: list[str]) -> bool:
    folded = answer.casefold()
    return any(keyword.casefold() in folded for keyword in keywords)


def test_ask_cases_fixture_modes_and_keywords():
    data = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    passages = data["passages"]
    for case in data["cases"]:
        answer, _citations, mode, _hint = extractive_answer(
            case["question"],
            passages,
            case["destination"],
            use_lexicon=True,
        )
        if case["expect"] == "not_covered":
            assert mode == "not_covered", case["id"]
            continue
        assert mode == "answered", case["id"]
        assert _keyword_hit(answer, case["keywords"]), case["id"]
