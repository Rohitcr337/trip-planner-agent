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


LABELS = "ABCDEFGHIJ"


def build_review_sheet(
    rules_rows: list[dict[str, Any]],
    llm_rows: list[dict[str, Any]],
    *,
    seed: int = REVIEW_SEED,
    count: int = REVIEW_COUNT,
    variants: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build a blinded sheet; extra labelled sources (for example critic variants) are optional."""
    sources: dict[str, list[dict[str, Any]]] = {"rules": rules_rows, "llm": llm_rows}
    sources.update(variants or {})
    by_id: dict[str, dict[str, dict[str, Any]]] = {
        label: {
            row["id"]: row for row in rows
            if row.get("plan") and row.get("status") != "no_draft"
        }
        for label, rows in sources.items()
    }
    common_ids = sorted(set.intersection(*(set(rows) for rows in by_id.values())))
    if len(common_ids) < count:
        raise ValueError(
            f"Need {count} trips with plans from every source; found {len(common_ids)}."
        )

    labels = list(sources)
    letters = LABELS[: len(labels)]
    choice = " or ".join(letters)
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
        plan_pairs = [(label, by_id[label][trip_id]["plan"]) for label in labels]
        rng.shuffle(plan_pairs)
        mapping = {letter: source for letter, (source, _) in zip(letters, plan_pairs)}
        key["trips"][trip_id] = mapping
        request = by_id["rules"][trip_id].get("request") or by_id["llm"][trip_id].get("request") or {}
        interests = ", ".join(request.get("interests") or []) or "not specified"
        sections.extend([
            f"## Trip {trip_id}",
            "",
            f"Destination: {request.get('destination', by_id['rules'][trip_id].get('destination', 'unknown'))}  ",
            f"Days: {request.get('days', 'unknown')}  ",
            f"Budget: INR {request.get('budget', 'unknown')}  ",
            f"Interests: {interests}",
            "",
        ])
        for letter, (_, plan) in zip(letters, plan_pairs):
            sections.extend([f"### Plan {letter}", "", _render_plan(plan), ""])
        sections.extend([f"Your choice ({choice}): ____________________", "", "Reason: ____________________", "", "---", ""])
    return "\n".join(sections).rstrip() + "\n", key


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a blind itinerary preference review sheet.")
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--llm", type=Path, default=DEFAULT_LLM)
    parser.add_argument("--sheet", type=Path, default=DEFAULT_SHEET)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    parser.add_argument(
        "--variant", action="append", default=[], metavar="LABEL=PATH",
        help="Add another source, for example a critic variant, as LABEL=PATH. Repeatable.",
    )
    return parser


def _parse_variants(
    items: list[str], parser: argparse.ArgumentParser
) -> dict[str, list[dict[str, Any]]]:
    variants: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        label, separator, raw_path = item.partition("=")
        label = label.strip()
        if not separator or not label or not raw_path.strip():
            parser.error(f"--variant must be LABEL=PATH, got {item!r}")
        if label in {"rules", "llm"} or label in variants:
            parser.error(f"--variant label {label!r} is not allowed")
        variants[label] = _load_rows(Path(raw_path.strip()))
    return variants


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    variants = _parse_variants(args.variant, parser)
    sheet, key = build_review_sheet(
        _load_rows(args.rules), _load_rows(args.llm), variants=variants,
    )
    args.sheet.parent.mkdir(parents=True, exist_ok=True)
    args.key.parent.mkdir(parents=True, exist_ok=True)
    args.sheet.write_text(sheet, encoding="utf-8")
    args.key.write_text(json.dumps(key, indent=2), encoding="utf-8")
    print(f"Review sheet saved to {args.sheet}")
    print(f"Review key saved to {args.key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
