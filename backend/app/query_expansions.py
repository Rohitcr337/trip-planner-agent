"""Read generated interest vocabulary and expand retrieval queries."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPANSIONS_PATH = ROOT / "data" / "interest_expansions.json"
INTEREST_SUGGESTIONS = (
    "history", "food", "culture", "beaches", "nature", "shopping",
    "nightlife", "temples", "architecture", "markets", "relaxation",
)


def _keys(interests: list[str]) -> set[str]:
    tokens = {
        token
        for interest in interests
        for token in re.findall(r"[a-z0-9]+", str(interest).casefold())
    }
    aliases = {
        "beach": "beaches", "coast": "beaches", "dining": "food",
        "eating": "food", "historical": "history", "arts": "culture",
        "wildlife": "nature", "hiking": "adventure", "sights": "sightseeing",
    }
    return {aliases.get(token, token) for token in tokens}


def expand_query(interests: list[str], city: str, path: Path | None = None) -> str:
    """Append saved terms relevant to the supplied interests; missing data is a no-op."""
    original = " ".join(str(value) for value in interests).strip()
    if not original:
        return original
    file_path = path or EXPANSIONS_PATH
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        city_data = payload.get("cities", {}).get(city, {})
        vocabulary = city_data.get("interests", {})
    except (OSError, ValueError, AttributeError):
        return original
    terms: list[str] = []
    seen = set(re.findall(r"[a-z0-9]+", original.casefold()))
    for key in sorted(_keys(interests)):
        values = vocabulary.get(key, [])
        if not isinstance(values, list):
            continue
        for value in values:
            if not isinstance(value, str):
                continue
            normalized = " ".join(value.casefold().split())
            if len(normalized) < 3 or normalized in seen:
                continue
            seen.add(normalized)
            terms.append(normalized)
    return " ".join([original, *terms]) if terms else original
