"""Score completed blind itinerary reviews using the ignored answer key."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_SHEET = PROJECT_ROOT / "eval" / "review_sheet.md"
DEFAULT_KEY = PROJECT_ROOT / "eval" / "review_key.json"
_TRIP = re.compile(r"(?m)^## Trip ([^\r\n]+)\s*$")
_CHOICE = re.compile(r"(?m)^Your choice \(([A-Z](?: or [A-Z])*)\):\s*([A-Z])\s*$")


def read_choices(sheet: str) -> dict[str, str]:
    matches = list(_TRIP.finditer(sheet))
    choices = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(sheet)
        section = sheet[match.end():end]
        choice = _CHOICE.search(section)
        if choice:
            choices[match.group(1).strip()] = choice.group(2)
    return choices


def score_reviews(sheet: str, key: dict[str, Any]) -> dict[str, Any]:
    choices = read_choices(sheet)
    totals: dict[str, int] = {}
    scored = 0
    for trip_id, choice in choices.items():
        mapping = key.get("trips", {}).get(trip_id, {})
        planner = mapping.get(choice)
        if planner is None:
            continue
        totals[planner] = totals.get(planner, 0) + 1
        scored += 1
    return {
        "rules_preferred": totals.get("rules", 0),
        "llm_preferred": totals.get("llm", 0),
        "preferred": totals,
        "scored": scored,
        "unscored": max(len(key.get("trips", {})) - scored, 0),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Score a filled blind itinerary review sheet.")
    parser.add_argument("--sheet", type=Path, default=DEFAULT_SHEET)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    sheet = args.sheet.read_text(encoding="utf-8")
    key = json.loads(args.key.read_text(encoding="utf-8"))
    result = score_reviews(sheet, key)
    print(f"Rules preferred: {result['rules_preferred']}")
    print(f"LLM preferred: {result['llm_preferred']}")
    for label, count in sorted(result["preferred"].items()):
        if label not in {"rules", "llm"}:
            print(f"{label} preferred: {count}")
    print(f"Unscored trips: {result['unscored']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
