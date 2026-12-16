"""Shared, deterministic vocabulary for ranking and evaluating guide candidates."""
from __future__ import annotations

import re
from typing import Any


# These words rank evidence already in a guide. They never generate place names.
INTEREST_LEXICON: dict[str, frozenset[str]] = {
    "history": frozenset({"historic", "historical", "fort", "palace", "heritage", "ruins", "royal", "dynasty", "monument", "archaeological"}),
    "culture": frozenset({"art", "dance", "music", "tradition", "festival", "craft", "textile", "performance", "language", "ritual"}),
    "beaches": frozenset({"beach", "coast", "sea", "shoreline", "sand", "surf", "water sports", "sunset", "fishing", "island"}),
    "food": frozenset({"cuisine", "food", "restaurant", "cafe", "meal", "street food", "sweets", "thali", "dhaba", "market"}),
    "nature": frozenset({"garden", "park", "lake", "hill", "forest", "wildlife", "waterfall", "bird", "nature", "trail"}),
    "architecture": frozenset({"palace", "temple", "church", "cathedral", "colonial", "portuguese", "building", "facade", "fort", "monument"}),
    "shopping": frozenset({"bazaar", "market", "shop", "handicraft", "textile", "emporium", "souvenir", "craft", "shopping", "store"}),
    "family": frozenset({"kids", "children", "family", "safe", "zoo", "aquarium", "amusement", "park", "picnic", "easy"}),
    "adventure": frozenset({"trek", "hiking", "climb", "kayak", "surf", "cycling", "rafting", "safari", "outdoor", "adventure"}),
    "sightseeing": frozenset({"attraction", "landmark", "sight", "view", "fort", "temple", "museum", "palace", "beach", "monument"}),
}

INTEREST_ALIASES: dict[str, str] = {
    "beach": "beaches", "coast": "beaches", "dining": "food", "eating": "food",
    "historical": "history", "heritage": "history", "arts": "culture",
    "sight": "sightseeing", "sights": "sightseeing", "sightseeing": "sightseeing",
    "architecture": "architecture", "wildlife": "nature", "hiking": "adventure",
}

EXCLUDE_NAME_WORDS = ("souvenir shop", "government shop", "emporium")

FOOD_CANDIDATE_WORDS = (
    "restaurant", "restaurants", "cafe", "cafes", "café", "food stall",
    "food stalls", "sweet shop", "sweets", "thali", "dhaba", "street food",
)

DEMONYM_WORDS = frozenset({
    "goan", "indian", "rajasthani", "tamil", "konkani", "portuguese",
    "british", "french", "mughal", "northern", "southern", "eastern",
    "western", "central", "local", "traditional", "famous", "popular",
})

FOOD_NAME_WORDS = (
    "thali", "biryani", "dosa", "idli", "vada", "sambar", "curry",
    "kebab", "ghewar", "kachori", "feni", "seafood", "cafe", "restaurant",
    "shack", "bakery", "sweets",
)

MEAT_WORDS = frozenset({
    "chicken", "mutton", "lamb", "beef", "pork", "fish", "prawn", "shrimp",
    "crab", "seafood", "egg", "kebab",
})
NIGHTLIFE_WORDS = frozenset({
    "nightclub", "club", "bar", "pub", "rave", "casino", "nightlife", "party",
})
FAMILY_WORDS = frozenset({
    "family", "children", "kids", "park", "zoo", "museum", "beach", "garden",
})


def contains_any_word(text: str, words) -> bool:
    searchable = str(text or "").casefold()
    return any(
        re.search(rf"\b{re.escape(word)}\b", searchable)
        for word in words
    )


def stop_reasons(request: dict[str, Any], stop: dict[str, Any]) -> list[str]:
    """Return up to two evidence-backed labels for a finished stop."""
    kind = stop.get("kind")
    text = " ".join(
        str(stop.get(field) or "")
        for field in ("name", "kind", "excerpt", "notes", "area")
    )
    reasons: list[str] = []
    if request.get("with_children") and contains_any_word(text, FAMILY_WORDS):
        reasons.append("Good with children")
    requested = canonical_interests(request.get("interests") or [])
    for interest in INTEREST_LEXICON:
        if interest in requested and interest_score([interest], text, kind) > 0:
            reasons.append(f"Matches {interest}")
        if len(reasons) >= 2:
            break
    return reasons[:2]


def _tokens(value: str) -> set[str]:
    result = set()
    for word in re.findall(r"[a-z0-9]+", value.casefold()):
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 4 and word.endswith("es"):
            word = word[:-2]
        elif len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        result.add(word)
    return result


def canonical_interests(interests: list[str]) -> set[str]:
    canonical = set()
    for interest in interests:
        words = [
            word for word in re.findall(r"[a-z0-9]+", str(interest).casefold())
            if word not in {"and", "or"}
        ]
        if not words:
            continue
        normalized_words = _tokens(" ".join(words))
        key = " ".join(sorted(normalized_words))
        if key in INTEREST_ALIASES:
            canonical.add(INTEREST_ALIASES[key])
            continue
        if key in INTEREST_LEXICON:
            canonical.add(key)
            continue
        word_categories = {
            INTEREST_ALIASES.get(word, word)
            for word in normalized_words
            if INTEREST_ALIASES.get(word, word) in INTEREST_LEXICON
        }
        canonical.update(word_categories or {" ".join(words)})
    return canonical


def interest_score(interests: list[str], text: str, kind: str | None = None) -> int:
    """Count lexicon overlap for ranking already-extracted candidate evidence."""
    requested = canonical_interests(interests)
    words = _tokens(text)
    score = 0
    for interest, vocabulary in INTEREST_LEXICON.items():
        if interest not in requested:
            continue
        for phrase in vocabulary:
            phrase_words = _tokens(phrase)
            if phrase_words and phrase_words <= words:
                score += 1
    if "food" in requested and kind == "food":
        score += 2
    return score


def interest_coverage(interests: list[str], name: str, kind: str | None, excerpt: str) -> float:
    """Share of requested interest categories evidenced by a stop."""
    requested = {
        interest for interest in canonical_interests(interests)
    }
    if not requested:
        return 0.0
    text = f"{name} {kind or ''} {excerpt}"
    matched = {
        interest for interest in requested
        if interest_score([interest], text, kind) > 0
    }
    return len(matched) / len(requested)


def trip_interest_coverage(interests: list[str], stops: list[dict[str, Any]]) -> float:
    """Share of requested interest categories evidenced by any stop in a plan."""
    requested = {
        interest for interest in canonical_interests(interests)
        if interest in INTEREST_LEXICON
    }
    if not requested:
        return 0.0
    covered = set()
    for interest in requested:
        if any(
            interest_score(
                [interest],
                f"{stop.get('name', '')} {stop.get('kind') or ''} {stop.get('excerpt', '')}",
                stop.get("kind"),
            ) > 0
            for stop in stops
        ):
            covered.add(interest)
    return len(covered) / len(requested)
