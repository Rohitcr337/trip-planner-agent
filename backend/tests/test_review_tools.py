import json

import pytest

from scripts.make_review_sheet import build_review_sheet, main as make_main
from scripts.score_review import main as score_main, score_reviews


def _row(index, planner, name):
    return {
        "id": f"trip-{index}", "planner": planner, "status": "planned",
        "destination": "Jaipur",
        "request": {"destination": "Jaipur", "days": 1, "budget": 5000,
                    "interests": ["history"], "style": "relaxed"},
        "plan": {"days": [{"day": 1, "stops": [{
            "name": name, "area": "Old City", "kind": "sight",
            "time_slot": "morning", "est_cost_inr": 100,
            "excerpt": "A historic site with stone walls and courtyard views.",
        }]}]},
    }


def test_review_sheet_selects_ten_seeded_trip_pairs_and_hides_planner_labels():
    rules = [_row(i, "rules", f"Sample Place {i}") for i in range(12)]
    llm = [_row(i, "llm", f"Sample Place {i}") for i in range(12)]
    first_sheet, first_key = build_review_sheet(rules, llm, seed=17)
    second_sheet, second_key = build_review_sheet(rules, llm, seed=17)
    assert first_sheet == second_sheet
    assert first_key == second_key
    assert len(first_key["trips"]) == 10
    assert first_sheet.count("### Plan A") == 10
    assert first_sheet.count("### Plan B") == 10
    assert "Choice: A, B or tie" in first_sheet
    assert "Reason: ____________________" in first_sheet
    assert "Sample Place" in first_sheet
    assert "Guide Place" not in first_sheet and "Model Place" not in first_sheet
    assert "rules" not in first_sheet.casefold() and "llm" not in first_sheet.casefold()
    for mapping in first_key["trips"].values():
        assert set(mapping) == {"A", "B"}
        assert set(mapping.values()) == {"rules", "llm"}


def test_review_sheet_requires_ten_shared_plans():
    with pytest.raises(ValueError, match="Need 10 trips"):
        build_review_sheet([_row(1, "rules", "A")], [_row(1, "llm", "B")])


def test_review_sheet_includes_extra_critic_variants():
    rules = [_row(i, "rules", f"Sample Place {i}") for i in range(12)]
    llm = [_row(i, "llm", f"Sample Place {i}") for i in range(12)]
    critic = [_row(i, "rules", f"Sample Place {i}") for i in range(12)]
    sheet, key = build_review_sheet(rules, llm, seed=5, variants={"critic_rules": critic})
    assert sheet.count("### Plan A") == 10
    assert sheet.count("### Plan B") == 10
    assert sheet.count("### Plan C") == 10
    assert "Choice: A, B, C or tie" in sheet
    for mapping in key["trips"].values():
        assert set(mapping) == {"A", "B", "C"}
        assert set(mapping.values()) == {"rules", "llm", "critic_rules"}


def test_score_sheet_counts_preferences_across_three_variants():
    sheet = "## Trip one\nYour choice (A or B or C): C\n"
    key = {"trips": {"one": {"A": "rules", "B": "llm", "C": "critic_rules"}}}
    result = score_reviews(sheet, key)
    assert result["rules_preferred"] == 0
    assert result["llm_preferred"] == 0
    assert result["preferred"] == {"critic_rules": 1}
    assert result["scored"] == 1


def test_make_review_sheet_cli_accepts_a_critic_variant(tmp_path):
    rules_path = tmp_path / "rules.json"
    llm_path = tmp_path / "llm.json"
    variant_path = tmp_path / "critic.json"
    rules_path.write_text(json.dumps({"results": [_row(i, "rules", f"Guide Place {i}") for i in range(10)]}), encoding="utf-8")
    llm_path.write_text(json.dumps({"results": [_row(i, "llm", f"Model Place {i}") for i in range(10)]}), encoding="utf-8")
    variant_path.write_text(json.dumps({"results": [_row(i, "rules", f"Critic Place {i}") for i in range(10)]}), encoding="utf-8")
    sheet_path = tmp_path / "review.md"
    key_path = tmp_path / "key.json"
    assert make_main([
        "--rules", str(rules_path), "--llm", str(llm_path),
        "--sheet", str(sheet_path), "--key", str(key_path),
        "--variant", f"critic_rules={variant_path}",
    ]) == 0
    key = json.loads(key_path.read_text(encoding="utf-8"))
    assert all(len(mapping) == 3 for mapping in key["trips"].values())
    assert "Plan C" in sheet_path.read_text(encoding="utf-8")


def test_make_review_sheet_rejects_reserved_variant_labels(tmp_path):
    with pytest.raises(SystemExit):
        make_main([
            "--rules", str(tmp_path / "rules.json"), "--llm", str(tmp_path / "llm.json"),
            "--variant", "rules=whatever.json",
        ])


def test_score_sheet_counts_preferences_and_unanswered_trips():
    rules = [_row(i, "rules", f"Guide Place {i}") for i in range(10)]
    llm = [_row(i, "llm", f"Model Place {i}") for i in range(10)]
    sheet, key = build_review_sheet(rules, llm, seed=9)
    choices = []
    expected = {"rules": 0, "llm": 0}
    for index, mapping in enumerate(key["trips"].values()):
        choice = "A" if index < 6 else "B"
        expected[mapping[choice]] += 1
        choices.append(choice)
    filled = sheet
    for choice in choices:
        filled = filled.replace(
            "Choice: A, B or tie",
            f"Choice: {choice}", 1,
        )
    result = score_reviews(filled, key)
    assert result["rules_preferred"] == expected["rules"]
    assert result["llm_preferred"] == expected["llm"]
    assert result["scored"] == 10
    assert result["unscored"] == 0


def test_make_review_sheet_cli_writes_sheet_and_key(tmp_path):
    rules_path = tmp_path / "rules.json"
    llm_path = tmp_path / "llm.json"
    rules_path.write_text(json.dumps({"results": [_row(i, "rules", f"Guide Place {i}") for i in range(10)]}), encoding="utf-8")
    llm_path.write_text(json.dumps({"results": [_row(i, "llm", f"Model Place {i}") for i in range(10)]}), encoding="utf-8")
    sheet_path = tmp_path / "review.md"
    key_path = tmp_path / "key.json"
    assert make_main([
        "--rules", str(rules_path), "--llm", str(llm_path),
        "--sheet", str(sheet_path), "--key", str(key_path),
    ]) == 0
    assert sheet_path.exists()
    assert len(json.loads(key_path.read_text(encoding="utf-8"))["trips"]) == 10


def test_score_review_cli_reads_filled_sheet_and_prints_counts(tmp_path, capsys):
    sheet_path = tmp_path / "review.md"
    key_path = tmp_path / "key.json"
    sheet_path.write_text(
        "## Trip one\nChoice: A\n\n## Trip two\nChoice: B\n",
        encoding="utf-8",
    )
    key_path.write_text(json.dumps({"trips": {
        "one": {"A": "rules", "B": "llm"},
        "two": {"A": "llm", "B": "rules"},
    }}), encoding="utf-8")
    assert score_main(["--sheet", str(sheet_path), "--key", str(key_path)]) == 0
    output = capsys.readouterr().out
    assert "Rules preferred: 2" in output
    assert "LLM preferred: 0" in output
    assert "Tie: 0" in output
    assert "Trip one: A" in output
    assert "Trip two: B" in output
    assert "Unscored trips: 0" in output


@pytest.mark.parametrize(
    "line,expected",
    [
        ("Choice: b", "B"),
        ("choice: Plan A", "A"),
        ("Your choice (A or B): A.", "A"),
        ("Choice: B - nicer fit", "B"),
        ("Your choice (A or B): ________B____________", "B"),
        ("Choice: plan b", "B"),
    ],
)
def test_score_review_accepts_choice_spellings(line, expected):
    sheet = f"## Trip one\n{line}\n"
    key = {"trips": {"one": {"A": "rules", "B": "llm"}}}
    result = score_reviews(sheet, key)
    assert result["choices"] == {"one": expected}
    assert result["scored"] == 1
    assert result["ties"] == 0


@pytest.mark.parametrize("line", ["Choice: tie", "Choice: T", "Choice: Tie - both work"])
def test_score_review_counts_ties_without_a_planner_preference(line):
    sheet = f"## Trip one\n{line}\n"
    key = {"trips": {"one": {"A": "rules", "B": "llm"}}}
    result = score_reviews(sheet, key)
    assert result["choices"] == {"one": "tie"}
    assert result["ties"] == 1
    assert result["scored"] == 1
    assert result["unscored"] == 0
    assert result["preferred"] == {}


def test_score_review_ignores_reason_lines():
    sheet = "## Trip one\nChoice: B\nReason: A\n\n## Trip two\nChoice: tie\n"
    key = {"trips": {
        "one": {"A": "rules", "B": "llm"},
        "two": {"A": "rules", "B": "llm"},
    }}
    result = score_reviews(sheet, key)
    assert result["choices"] == {"one": "B", "two": "tie"}
    assert result["llm_preferred"] == 1
    assert result["ties"] == 1


def test_score_review_reports_not_understood_choice(tmp_path, capsys):
    sheet_path = tmp_path / "review.md"
    key_path = tmp_path / "key.json"
    sheet_path.write_text("## Trip one\nChoice: maybe\n", encoding="utf-8")
    key_path.write_text(json.dumps({"trips": {"one": {"A": "rules", "B": "llm"}}}), encoding="utf-8")
    assert score_main(["--sheet", str(sheet_path), "--key", str(key_path)]) == 0
    output = capsys.readouterr().out
    assert "Trip one: not understood: Choice: maybe" in output
    assert "Tie: 0" in output
    assert "Unscored trips: 1" in output
