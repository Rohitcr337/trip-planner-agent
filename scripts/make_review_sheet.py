"""Create a blinded, fixed-seed plan preference sheet from saved evaluations."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_RULES = PROJECT_ROOT / "eval" / "results_rules.json"
DEFAULT_LLM = PROJECT_ROOT / "eval" / "results_llm.json"
DEFAULT_SHEET = PROJECT_ROOT / "eval" / "review_sheet.md"
DEFAULT_KEY = PROJECT_ROOT / "eval" / "review_key.json"
REVIEW_COUNT = 10
REVIEW_SEED = 20261208


def _load_rows(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("results", [])


def _render_plan(plan: dict[str, Any]) -> str:
    lines = []
    for day in plan.get("days", []):
        lines.append(f"#### Day {day.get('day', '?')}")
        stops = day.get("stops", [])
        if not stops:
            lines.append("No stops")
        for stop in stops:
            time_slot = stop.get("time_slot") or "Time unknown"
            name = stop.get("name") or "Unnamed stop"
            area = stop.get("area") or "Area unknown"
            kind = stop.get("kind") or "kind unknown"
            cost = stop.get("est_cost_inr")
            cost_text = "estimate unavailable" if cost is None else f"INR {float(cost):.0f} estimated"
            lines.append(f"- **{time_slot}: {name}** ({area}; {kind}; {cost_text})")
            excerpt = str(stop.get("excerpt") or "").strip()
            if excerpt:
                lines.append(f"  - {excerpt}")
        lines.append("")
    return "\n".join(lines).rstrip()


def build_review_sheet(
    rules_rows: list[dict[str, Any]],
    llm_rows: list[dict[str, Any]],
    *,
    seed: int = REVIEW_SEED,
    count: int = REVIEW_COUNT,
) -> tuple[str, dict[str, Any]]:
    rules_by_id = {
        row["id"]: row for row in rules_rows
        if row.get("plan") and row.get("status") != "no_draft"
    }
    llm_by_id = {
        row["id"]: row for row in llm_rows
        if row.get("plan") and row.get("status") != "no_draft"
    }
    common_ids = sorted(set(rules_by_id) & set(llm_by_id))
    if len(common_ids) < count:
        raise ValueError(
            f"Need {count} trips with plans from both planners; found {len(common_ids)}."
        )

    rng = random.Random(seed)
    selected_ids = rng.sample(common_ids, count)
    key: dict[str, Any] = {"seed": seed, "trips": {}}
    sections = [
        "# Blind itinerary review",
        "",
        "For each trip, choose the plan you prefer and briefly say why. Planner labels are hidden until scoring.",
        "",
    ]
    for trip_id in selected_ids:
        rules_row = rules_by_id[trip_id]
        llm_row = llm_by_id[trip_id]
        plan_pairs = [("rules", rules_row["plan"]), ("llm", llm_row["plan"])]
        rng.shuffle(plan_pairs)
        labels = {label: planner for label, (planner, _) in zip(("A", "B"), plan_pairs)}
        key["trips"][trip_id] = labels
        request = rules_row.get("request") or llm_row.get("request") or {}
        interests = ", ".join(request.get("interests") or []) or "not specified"
        sections.extend([
            f"## Trip {trip_id}",
            "",
            f"Destination: {request.get('destination', rules_row.get('destination', 'unknown'))}  ",
            f"Days: {request.get('days', 'unknown')}  ",
            f"Budget: INR {request.get('budget', 'unknown')}  ",
            f"Interests: {interests}",
            "",
        ])
        for label, (_, plan) in zip(("A", "B"), plan_pairs):
            sections.extend([f"### Plan {label}", "", _render_plan(plan), ""])
        sections.extend(["Your choice (A or B): ____________________", "", "Reason: ____________________", "", "---", ""])
    return "\n".join(sections).rstrip() + "\n", key


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a blind itinerary preference review sheet.")
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--llm", type=Path, default=DEFAULT_LLM)
    parser.add_argument("--sheet", type=Path, default=DEFAULT_SHEET)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    sheet, key = build_review_sheet(_load_rows(args.rules), _load_rows(args.llm))
    args.sheet.parent.mkdir(parents=True, exist_ok=True)
    args.key.parent.mkdir(parents=True, exist_ok=True)
    args.sheet.write_text(sheet, encoding="utf-8")
    args.key.write_text(json.dumps(key, indent=2), encoding="utf-8")
    print(f"Review sheet saved to {args.sheet}")
    print(f"Review key saved to {args.key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
