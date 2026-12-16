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
_CHOICE_WORD = re.compile(r"\bchoice\b", re.I)
_TOKEN = re.compile(r"(?i)\b(tie|t|plan\s+[A-Z]|[A-Z])\b")
_STRUCTURAL = re.compile(
    r"(?i)^\s*(?:#{1,6}\b|[-*•]\s|\(|destination\s*:|days\s*:|budget\s*:|"
    r"interests\s*:|plan\s+[A-Z]\b|day\s+\d|morning\s*:|afternoon\s*:|evening\s*:)"
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("_", " ")).strip()


def _is_reason_line(line: str) -> bool:
    low = line.lower()
    choice_at = low.find("choice")
    reason_at = low.find("reason")
    return reason_at != -1 and (choice_at == -1 or reason_at < choice_at)


def _choice_payload(line: str) -> str:
    clean = _clean(line)
    low = clean.lower()
    choice_at = low.find("choice")
    if choice_at == -1:
        return clean
    after = clean[choice_at:]
    marker = re.search(r"[:=]", after)
    if marker:
        return after[marker.end():].strip()
    payload = re.sub(r"^\s*choice\b", "", after, flags=re.I)
    payload = re.sub(r"^\s*\([^)]*\)", "", payload)
    return payload.strip()


def _is_option_list(text: str) -> bool:
    compact = re.sub(r"\s+", " ", text.strip().lower())
    if not compact:
        return False
    if not re.fullmatch(r"[a-z](?:\s*,\s*[a-z])*(?:\s+or\s+tie)?", compact):
        return False
    return "," in compact or " or tie" in compact


def _first_choice_token(text: str, *, anchored: bool = False) -> str | None:
    if _is_option_list(text):
        return None
    if anchored:
        text = re.sub(r"^[\s_\-\u2013\u2014:;.()\[\]]+", "", text)
        match = _TOKEN.match(text)
        matches = [match] if match else []
    else:
        matches = list(_TOKEN.finditer(text))
    for match in matches:
        token = match.group(1)
        low = token.lower()
        if low in {"tie", "t"}:
            return "tie"
        plan = re.fullmatch(r"plan\s+([A-Z])", token, re.I)
        if plan:
            return plan.group(1).upper()
        if re.fullmatch(r"[A-Z]", token, re.I):
            return token.upper()
    return None


def _entry_for_section(section: str) -> dict[str, str | None]:
    lines = section.splitlines()
    saw_marker = False
    first_marker_raw = ""
    for line in lines:
        if _is_reason_line(line) or not _CHOICE_WORD.search(line):
            continue
        saw_marker = True
        payload = _choice_payload(line)
        token = _first_choice_token(payload)
        if token is not None:
            return {"choice": token, "raw": line.strip()}
        if not first_marker_raw:
            first_marker_raw = line.strip()
    if saw_marker:
        return {"choice": None, "raw": first_marker_raw}

    candidates = [line for line in lines if line.strip()]
    for line in reversed(candidates[-8:]):
        if _is_reason_line(line) or _STRUCTURAL.match(line):
            continue
        token = _first_choice_token(line, anchored=True)
        if token is not None:
            return {"choice": token, "raw": line.strip()}
    return {"choice": None, "raw": ""}


def read_choices(sheet: str) -> dict[str, dict[str, str | None]]:
    matches = list(_TRIP.finditer(sheet))
    choices: dict[str, dict[str, str | None]] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(sheet)
        choices[match.group(1).strip()] = _entry_for_section(sheet[match.end():end])
    return choices


def score_reviews(sheet: str, key: dict[str, Any]) -> dict[str, Any]:
    choices = read_choices(sheet)
    totals: dict[str, int] = {}
    parsed: dict[str, str] = {}
    not_understood: dict[str, str] = {}
    scored = 0
    ties = 0
    for trip_id, mapping in key.get("trips", {}).items():
        entry = choices.get(trip_id) or {}
        choice = entry.get("choice")
        raw = entry.get("raw") or ""
        if choice is None:
            not_understood[trip_id] = raw
            continue
        if choice == "tie":
            parsed[trip_id] = choice
            scored += 1
            ties += 1
            continue
        planner = mapping.get(choice)
        if planner is None:
            not_understood[trip_id] = raw
            continue
        parsed[trip_id] = choice
        totals[planner] = totals.get(planner, 0) + 1
        scored += 1
    trip_count = len(key.get("trips", {}))
    return {
        "rules_preferred": totals.get("rules", 0),
        "llm_preferred": totals.get("llm", 0),
        "preferred": totals,
        "ties": ties,
        "choices": parsed,
        "not_understood": not_understood,
        "scored": scored,
        "unscored": max(trip_count - scored, 0),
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
    print(f"Tie: {result['ties']}")
    for trip_id in key.get("trips", {}):
        choice = result["choices"].get(trip_id)
        if choice is not None:
            print(f"Trip {trip_id}: {choice}")
        else:
            raw = result["not_understood"].get(trip_id) or "(no choice line found)"
            print(f"Trip {trip_id}: not understood: {raw}")
    print(f"Unscored trips: {result['unscored']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
