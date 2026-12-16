"""Deterministic local itinerary samples grounded in retrieved passages."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

from backend.app.text import clean_text
from backend.app.itinerary import kind_from_name, kind_from_section
from backend.app.itinerary import MAX_PROMPT_PASSAGE_CHARS
from backend.app.costs import stop_cost
from backend.app.candidate_rules import (
    DEMONYM_WORDS, EXCLUDE_NAME_WORDS, FAMILY_WORDS, FOOD_CANDIDATE_WORDS,
    FOOD_NAME_WORDS, MEAT_WORDS, NIGHTLIFE_WORDS, canonical_interests,
    contains_any_word, interest_score,
)


TIME_SLOTS = {
    "relaxed": ("morning", "afternoon", "evening"),
    "packed": ("morning", "afternoon", "evening", "evening"),
}
OUTDOOR_TERMS = ("beach", "fort", "garden", "hill", "waterfall", "park", "lake", "outdoor")
INDOOR_WORDS = (
    "museum", "gallery", "palace", "temple", "interior", "mall", "aquarium",
    "cinema", "restaurant", "cafe", "church", "library", "market hall",
)
OUTDOOR_WORDS = (
    "beach", "fort", "park", "lake", "trek", "viewpoint", "garden",
    "island", "waterfall",
)
BANNED_NAME_STARTS = {
    "a", "an", "and", "as", "at", "but", "by", "famous", "for", "from",
    "here", "if", "in", "indian", "it", "local", "many", "most", "now",
    "of", "once", "one", "our", "people", "several", "some", "southern",
    "northern", "eastern", "western", "the", "there", "they", "this", "visitors",
    "we", "you", "beaches", "tamil", "hindi", "marathi", "formerly",
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december", "christianity",
    "catholic", "hindu", "india", "rajasthan", "thomas",
}
_NAME_TRAILING_WORDS = {"and", "&", "of", "the", "in", "at", "to", "or", "for", "from"}
MAX_BASELINE_ITEMS = 8
MAX_BASELINE_DO_ITEMS = 4
MAX_BASELINE_FOOD_ITEMS = 4
BASELINE_ITEMS_BY_SECTION = {"see": MAX_BASELINE_ITEMS, "do": MAX_BASELINE_DO_ITEMS}
FOOD_INTEREST_WORDS = {"food", "eat", "restaurant", "cuisine", "dining"}
_LIST_ITEM = re.compile(r"(?:^|\s)-\s+")
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_PLACE_SUFFIX = re.compile(
    r"\b((?:[A-Z][A-Za-z’'-]*|and|of|the|&)(?:\s+(?:[A-Z][A-Za-z’'-]*|and|of|the|&)){0,3}\s+"
    r"(?i:Fort|Lake|Temple|Palace|Beach|Market|Bazaar|Bazaars|Museum|Hill|Hills|Island|"
    r"Garden|Sanctuary|Falls|Waterfall|Church|Cathedral|Square|Street|Park|Village|Mall|Malls|"
    r"Chicken|Curry|Dosa|Thali|Biryani|Dhani))\b"
)
_CONTEXT_PLACE = re.compile(
    r"\b(?:in|near|at|to)\s+"
    r"((?:[A-Z][A-Za-z’'-]*|and|&)(?:\s+(?:[A-Z][A-Za-z’'-]*|and|&|of|the)){0,3})"
)
ACTIVITY_SECTIONS = {"see", "do", "eat", "drink"}
EVENT_WORDS = (
    "festival", "procession", "parade", "fair", "ceremony",
    "commences", "annually",
)
MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
NON_VISIT_WORDS = ("cricket", "football", "hockey", "tennis")
PLACE_WORDS = (
    "fort", "temple", "beach", "museum", "park", "lake", "palace",
    "bazaar", "market",
)
NON_ATTRACTION_NAMES = frozenset({
    "bangladesh", "bangladeshi", "india", "indian", "nepal", "nepali",
    "sri lanka", "sri lankan", "pakistan", "pakistani", "portugal", "portuguese",
    "rajasthan", "tamil nadu", "kerala", "karnataka", "maharashtra", "gujarat",
    "bihar", "uttar pradesh", "west bengal", "goa", "south asia", "north india",
    "south india", "east india", "west india", "central india", "asia", "europe",
    "africa", "middle east", "north goa", "south goa",
})
CITY_DIRECTION_WORDS = frozenset({"central", "north", "south", "east", "west"})
_DISTRICT_PATTERNS = (
    re.compile(r"\b(?:North|South)\s+Goa\b", re.IGNORECASE),
    re.compile(r"\bBardez\b", re.IGNORECASE),
    re.compile(
        r"\b([A-Z][A-Za-z'’.-]*(?:\s+[A-Z][A-Za-z'’.-]*){0,2})\s+(?:district|taluka)\b",
        re.IGNORECASE,
    ),
)

CONNECTIVE_STARTS = (
    "it", "they", "this", "these", "those", "then", "he", "she",
    "also", "here", "there",
)


def _clean_bracketed_name(value: str) -> str:
    name = clean_text(value).strip()
    pairs = {"(": ")", "[": "]", "{": "}"}
    opening_positions: dict[str, list[int]] = {opening: [] for opening in pairs}
    for index, character in enumerate(name):
        if character in pairs:
            opening_positions[character].append(index)
        elif character in pairs.values():
            opener = next((open_char for open_char, close_char in pairs.items()
                           if close_char == character), None)
            if opener and opening_positions[opener]:
                opening_positions[opener].pop()
    unmatched = [
        positions[-1] for positions in opening_positions.values() if positions
    ]
    if unmatched:
        name = name[:min(unmatched)].rstrip()
    return name


def _valid_name(value: str, city: str) -> str | None:
    name = _clean_bracketed_name(value)
    name = name.strip(" \t\r\n:;,.!?—–-_'\"()[]{}")
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()
    words = name.split()
    while len(words) > 1 and words[0].casefold() in {"a", "an", "the", "at", "in"}:
        words.pop(0)
    name = " ".join(words)
    words = name.split()
    if not 1 <= len(words) <= 6 or name.casefold() == city.casefold():
        return None
    folded_name = name.casefold()
    if folded_name in NON_ATTRACTION_NAMES or folded_name in DEMONYM_WORDS:
        return None
    if len(words) == 2 and words[0].casefold() in CITY_DIRECTION_WORDS:
        if words[1].casefold() in {"jaipur", "chennai", "goa"}:
            return None
    first = re.sub(r"[^A-Za-z]+$", "", words[0]).casefold()
    if (not first or first[0].isdigit() or first in BANNED_NAME_STARTS
            or words[-1].casefold().strip(".,;:") in _NAME_TRAILING_WORDS
            or not words[0][0].isupper()):
        return None
    return name


def _fallback_candidates(text: str, city: str, passage_index: int, passage: dict[str, Any], allow_thin: bool = False) -> list[dict[str, Any]]:
    raw = str(passage.get("text") or "")
    found: list[tuple[int, str]] = []
    for match in _BOLD.finditer(raw):
        value = next(group for group in match.groups() if group is not None)
        name = _valid_name(value, city)
        if name:
            found.append((match.start(), name))
    for match in _PLACE_SUFFIX.finditer(text):
        name = _valid_name(match.group(1), city)
        if name:
            found.append((match.start(), name))
    for match in _CONTEXT_PLACE.finditer(text):
        name = _valid_name(match.group(1), city)
        if name and _area_from_passage(name, city) == city:
            found.append((match.start(), name))

    section = clean_text(str(passage.get("section") or "").casefold())
    if section in {"eat", "drink"}:
        sentences = re.split(r"(?<=[.!?])\s+", text)
        description = next(
            (sentence for sentence in sentences if len(sentence.split()) >= 4),
            "",
        )
        if description:
            food_name = _valid_name(f"{city} Restaurants", city)
            if food_name:
                found.append((0, food_name))

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    sentences = re.split(r"(?<=[.!?])\s+", text)
    for _, name in sorted(found, key=lambda item: item[0]):
        if name.casefold() in seen:
            continue
        sentence = next((part for part in sentences if name.casefold() in part.casefold()), text)
        description = _clean_excerpt(sentence)
        if section in {"eat", "drink"} and description and len(description.split()) >= 4:
            sentence = description
        minimum_words = 4 if section in {"eat", "drink"} else 6
        if _skip_item(name, description) or (not allow_thin and len(re.findall(r"[A-Za-z0-9]+", description)) < minimum_words):
            continue
        items.append({
            "name": name,
            "description": description,
            "passage_index": passage_index,
            "passage": passage,
        })
        seen.add(name.casefold())
    return items


def _passage_items(passage: dict[str, Any], passage_index: int, city: str, allow_thin: bool = False) -> list[dict[str, Any]]:
    section = clean_text(str(passage.get("section") or "").split(" > ")[-1]).casefold()
    if section not in ACTIVITY_SECTIONS:
        return []
    text = clean_text(str(passage.get("text") or ""))
    items: list[dict[str, Any]] = []
    has_item_separator = False
    for segment in _LIST_ITEM.split(text):
        if "—" not in segment:
            continue
        has_item_separator = True
        raw_name, raw_description = segment.split("—", 1)
        name = _valid_name(raw_name, city)
        description = _clean_excerpt(raw_description)
        minimum_words = 4 if section in {"eat", "drink"} else 6
        if (name and not _skip_item(name, description)
                and (allow_thin or len(re.findall(r"[A-Za-z0-9]+", description)) >= minimum_words)):
            items.append({
                "name": name,
                "description": description,
                "passage_index": passage_index,
                "passage": passage,
                "list_item": True,
            })
    if not items and not has_item_separator:
        items = _fallback_candidates(text, city, passage_index, passage, allow_thin=allow_thin)
    return items


def _all_items(
    passages: list[dict[str, Any]], city: str, passage_offset: int = 0,
    interests: list[str] | None = None, allow_thin: bool = False,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_excerpts: set[str] = set()
    for passage_index, passage in enumerate(passages, start=passage_offset):
        for item in _passage_items(passage, passage_index, city, allow_thin=allow_thin):
            cleaned_name = _valid_name(item["name"], city)
            if cleaned_name is None:
                continue
            item = dict(item)
            item["name"] = cleaned_name
            item["kind_override"] = _item_kind(item, interests or [])
            excerpt_key = _normalise_excerpt(item["description"])
            if (excerpt_key not in seen_excerpts
                    and not any(_names_overlap(item["name"], existing["name"]) for existing in items)):
                items.append(item)
                seen_excerpts.add(excerpt_key)
    return _rank_items(items, interests or [])


def _item_kind(item: dict[str, Any], interests: list[str]) -> str | None:
    section_kind = kind_from_section((item.get("passage") or {}).get("section"))
    if section_kind == "food":
        return "food"
    requested = canonical_interests(interests)
    searchable = f"{item.get('name', '')} {item.get('description', '')}".casefold()
    if "food" in requested and any(
        re.search(rf"\b{re.escape(term)}\b", searchable) for term in FOOD_CANDIDATE_WORDS
    ):
        return "food"
    return section_kind


def _sentence_containing(text: str, name: str) -> str:
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if name.casefold() in sentence.casefold():
            return _clean_excerpt(sentence)
    return ""


def _name_snippet(text: str, name: str) -> str:
    """Return a short window around a place name inside a longer passage."""
    folded = text.casefold()
    index = folded.find(name.casefold())
    if index < 0:
        return _clean_excerpt(text)
    start = max(0, index - 100)
    end = min(len(text), index + len(name) + 100)
    while start > 0 and not text[start].isspace():
        start -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    return _clean_excerpt(text[start:end])


def _named_place_candidates(
    all_passages: list[dict[str, Any]],
    city: str,
    passage_ids: dict[tuple[str, str, str, str], int],
    seen_names: set[str],
    *,
    include_food: bool,
    shop_filter: bool,
) -> list[dict[str, Any]]:
    """Add named places from non-itemized passages so small pools can use candidates."""
    extra: list[dict[str, Any]] = []
    for passage in all_passages:
        section = clean_text(str(passage.get("section") or "").split(" > ")[-1])
        section_kind = kind_from_section(section)
        if section_kind == "food" and not include_food:
            continue
        text = clean_text(str(passage.get("text") or ""))
        found: list[str] = []
        for match in _BOLD.finditer(text):
            value = next(group for group in match.groups() if group is not None)
            name = _valid_name(value, city)
            if name:
                found.append(name)
        for match in _PLACE_SUFFIX.finditer(text):
            name = _valid_name(match.group(1), city)
            if name:
                found.append(name)
        for match in _CONTEXT_PLACE.finditer(text):
            name = _valid_name(match.group(1), city)
            if name and _area_from_passage(name, city) == city:
                found.append(name)
        for name in dict.fromkeys(found):
            if _skip_item(name, text):
                continue
            description = _name_snippet(text, name) or _clean_excerpt(text)
            kind = section_kind or kind_from_name(f"{name} {description}")
            if kind is None or (kind == "food" and not include_food):
                continue
            if kind == "food" and not (
                _name_has_food_word(name)
                or (section.casefold() in {"eat", "drink"} and len(name.split()) >= 2)
            ):
                continue
            name_key = _normalise_place_name(name)
            if not name_key or name_key in seen_names:
                continue
            if shop_filter and any(
                phrase in name_key for phrase in EXCLUDE_NAME_WORDS
            ):
                continue
            excerpt, candidate_passage = _candidate_excerpt(
                {"name": name, "description": description, "passage": passage},
                all_passages,
            )
            candidate_passage = candidate_passage or passage
            key = (
                str(candidate_passage.get("source_name") or ""),
                str(candidate_passage.get("source_url") or ""),
                str(candidate_passage.get("section") or ""),
                str(candidate_passage.get("text") or ""),
            )
            passage_id = passage_ids.get(key)
            if passage_id is None:
                continue
            extra.append({
                "id": 0,
                "name": name,
                "kind": kind,
                "description": excerpt or description,
                "excerpt": excerpt,
                "area": _area_from_passage(excerpt or description, city),
                "passage_id": passage_id,
                "source": {
                    "source_name": str(candidate_passage.get("source_name") or ""),
                    "source_url": str(candidate_passage.get("source_url") or ""),
                    "section": str(candidate_passage.get("section") or ""),
                },
            })
            seen_names.add(name_key)
    return extra


def _candidate_preference_text(candidate: dict[str, Any]) -> str:
    return " ".join(
        str(candidate.get(field) or "")
        for field in ("name", "kind", "description", "excerpt")
    )


def _candidate_is_food(candidate: dict[str, Any]) -> bool:
    text = _candidate_preference_text(candidate)
    kind = candidate.get("kind") or kind_from_name(text)
    return kind == "food"


def _name_has_food_word(name: str) -> bool:
    words = re.findall(r"[a-z]+", name.casefold())
    return any(
        word in FOOD_NAME_WORDS
        or (word.endswith("s") and word[:-1] in FOOD_NAME_WORDS)
        for word in words
    )


def _acceptable_food_name(name: str, item: dict[str, Any]) -> bool:
    if _name_has_food_word(name):
        return True
    passage = item.get("passage") or {}
    section = clean_text(str(passage.get("section") or "").split(" > ")[-1]).casefold()
    return bool(item.get("list_item")) and section in {"eat", "drink"} and len(name.split()) >= 2


def build_candidate_pool(
    interest_passages: list[dict[str, Any]],
    baseline_passages: list[dict[str, Any]],
    all_passages: list[dict[str, Any]],
    city: str,
    interests: list[str],
    *,
    diet: str = "any",
    with_children: bool = False,
) -> list[dict[str, Any]]:
    """Parse ranked interest passages and guide-order baseline items as candidates."""
    selected_items = _all_items(interest_passages, city, interests=interests, allow_thin=True)
    for item in selected_items:
        item["from_interest_results"] = True
    interest_words = {
        word for interest in interests
        for word in re.findall(r"[a-z0-9]+", interest.casefold())
    }
    requested = canonical_interests(interests)
    include_food = bool(interest_words & FOOD_INTEREST_WORDS) or "food" in requested
    shop_filter = bool(requested & {"history", "culture", "sightseeing"})
    limits = dict(BASELINE_ITEMS_BY_SECTION)
    counts = {section: 0 for section in limits}
    food_count = 0
    for passage in baseline_passages:
        section = clean_text(str(passage.get("section") or "").split(" > ")[-1]).casefold()
        if section not in limits and (section not in {"eat", "drink"} or not include_food):
            continue
        if section in limits and counts[section] >= limits[section]:
            continue
        if section in {"eat", "drink"} and food_count >= MAX_BASELINE_FOOD_ITEMS:
            continue
        for item in _passage_items(passage, 0, city, allow_thin=True):
            if section in limits and counts[section] >= limits[section]:
                break
            if section in {"eat", "drink"} and food_count >= MAX_BASELINE_FOOD_ITEMS:
                break
            if section in limits:
                counts[section] += 1
            else:
                food_count += 1
            selected_items.append(item)

    if include_food:
        for passage in all_passages:
            for item in _passage_items(passage, 0, city, allow_thin=True):
                item_text = f"{item['name']} {item['description']}".casefold()
                if any(re.search(rf"\b{re.escape(word)}\b", item_text) for word in FOOD_CANDIDATE_WORDS):
                    item = dict(item)
                    item["kind_override"] = "food"
                    selected_items.append(item)

    if shop_filter:
        selected_items = [
            item for item in selected_items
            if not any(phrase in _normalise_place_name(item["name"]) for phrase in EXCLUDE_NAME_WORDS)
        ]
    interest_items = [item for item in selected_items if item.get("from_interest_results")]
    baseline_items = [item for item in selected_items if not item.get("from_interest_results")]
    selected_items = [*interest_items, *baseline_items]

    passage_ids: dict[tuple[str, str, str, str], int] = {}
    for index, passage in enumerate(all_passages, start=1):
        key = (
            str(passage.get("source_name") or ""), str(passage.get("source_url") or ""),
            str(passage.get("section") or ""), str(passage.get("text") or ""),
        )
        passage_ids.setdefault(key, index)

    result: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for item in selected_items:
        name = _valid_name(str(item.get("name", "")), city)
        passage = item.get("passage") or {}
        description, candidate_passage = _candidate_excerpt(item, all_passages)
        passage = candidate_passage or passage
        name_key = _normalise_place_name(name or "")
        excerpt_key = _normalise_excerpt(description)
        if not name or name_key in seen_names:
            continue
        key = (
            str(passage.get("source_name") or ""), str(passage.get("source_url") or ""),
            str(passage.get("section") or ""), str(passage.get("text") or ""),
        )
        passage_id = passage_ids.get(key)
        if passage_id is None:
            continue
        section = str(passage.get("section") or "")
        kind = item.get("kind_override") or kind_from_section(section)
        if kind == "food" and not _acceptable_food_name(name, item):
            continue
        candidate = {
            "id": len(result) + 1,
            "name": name,
            "kind": kind,
            "description": description,
            "excerpt": description,
            "area": _area_from_passage(description, city),
            "passage_id": passage_id,
            "source": {
                "source_name": str(passage.get("source_name") or ""),
                "source_url": str(passage.get("source_url") or ""),
                "section": section,
            },
        }
        result.append(candidate)
        seen_names.add(name_key)

    result.extend(_named_place_candidates(
        all_passages, city, passage_ids, seen_names,
        include_food=include_food, shop_filter=shop_filter,
    ))

    if diet == "vegetarian":
        result = [
            candidate for candidate in result
            if not (
                _candidate_is_food(candidate)
                and contains_any_word(
                    f"{candidate.get('name', '')} {candidate.get('description', '')}",
                    MEAT_WORDS,
                )
            )
        ]
    if with_children:
        result = [
            candidate for candidate in result
            if not contains_any_word(
                f"{candidate.get('name', '')} {candidate.get('description', '')}",
                NIGHTLIFE_WORDS,
            )
        ]
        result = sorted(
            result,
            key=lambda candidate: 0 if contains_any_word(
                _candidate_preference_text(candidate), FAMILY_WORDS
            ) else 1,
        )

    def prompt_candidate_size(candidate: dict[str, Any]) -> int:
        serialized = json.dumps(
            {key: candidate[key] for key in ("id", "name", "kind", "description", "source")},
            ensure_ascii=False,
        )
        return len(f"{candidate['id']}. {serialized}\n")

    while result and sum(prompt_candidate_size(candidate) for candidate in result) > MAX_PROMPT_PASSAGE_CHARS:
        result.pop()
    for candidate_id, candidate in enumerate(result, start=1):
        candidate["id"] = candidate_id
    return result


def _normalise_place_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _matches_avoid(name: str, avoid: list[str]) -> bool:
    normal_name = _normalise_place_name(name)
    for entry in avoid:
        normal_entry = _normalise_place_name(entry)
        if normal_entry and (normal_entry == normal_name
                             or normal_entry in normal_name
                             or normal_name in normal_entry):
            return True
    return False


def _rank_items(items: list[dict[str, Any]], interests: list[str]) -> list[dict[str, Any]]:
    def score(item: dict[str, Any]) -> int:
        return interest_score(
            interests, f"{item.get('name', '')} {item.get('description', '')}",
            item.get("kind_override") or _item_kind(item, interests),
        )

    return sorted(items, key=score, reverse=True)


def _names_overlap(first: str, second: str) -> bool:
    first_words = re.findall(r"[a-z0-9]+", first.casefold())
    second_words = re.findall(r"[a-z0-9]+", second.casefold())
    return any(
        first_words[start:start + len(second_words)] == second_words
        for start in range(len(first_words) - len(second_words) + 1)
    ) or any(
        second_words[start:start + len(first_words)] == first_words
        for start in range(len(second_words) - len(first_words) + 1)
    )


def _area_from_passage(text: str, city: str) -> str:
    text = clean_text(text)
    for pattern in _DISTRICT_PATTERNS:
        match = pattern.search(text)
        if match:
            return clean_text(match.group(1) if match.lastindex else match.group(0))
    return city


def _truncate_excerpt(value: str, maximum: int = 200) -> str:
    return _clean_excerpt(value, maximum)


def _clean_excerpt(value: str, maximum: int = 200) -> str:
    text = clean_text(value).strip(" \t\r\n:;,—–-_'\"")
    text = re.sub(r"^(?:[-*•]\s*)+", "", text)
    text = re.sub(r"\s+-\s+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" \t:;,—–-")
    if not text:
        return ""
    if text[0].islower():
        text = text[0].upper() + text[1:]

    if len(text) <= maximum:
        return text

    prefix = text[:maximum]
    complete_sentences = [
        match.end() for match in re.finditer(r"[.!?](?=\s|$)", prefix)
    ]
    if complete_sentences:
        text = prefix[:complete_sentences[-1]].strip()
    else:
        cut = prefix.rfind(" ")
        text = (prefix[:cut].rstrip(" ,;:-") if cut > 0 else "")
        if text:
            text += "..."
    return text


MIN_CANDIDATE_EXCERPT_WORDS = 6


def _candidate_excerpt(item: dict[str, Any], passages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Choose a useful, sufficiently long sentence tied to this guide item."""
    name = str(item.get("name") or "")
    name_norm = _normalise_place_name(name)
    name_count = len(name_norm.split())

    def qualify(value: str) -> str:
        cleaned = _clean_excerpt(value)
        cleaned = re.sub(
            rf"^{re.escape(name)}(?:\s*[—–:-]\s*|\s+)", "", cleaned, count=1,
            flags=re.IGNORECASE,
        ).strip()
        words = re.findall(r"[a-z0-9]+", cleaned.casefold())
        remaining = re.sub(re.escape(name_norm), " ", _normalise_place_name(cleaned))
        remaining_count = len(remaining.split())
        minimum_extra = max(2, MIN_CANDIDATE_EXCERPT_WORDS - name_count)
        if len(words) < MIN_CANDIDATE_EXCERPT_WORDS or remaining_count < minimum_extra:
            return ""
        return cleaned

    own = qualify(str(item.get("description") or ""))
    if own:
        return own, item.get("passage") or {}

    original_section = str((item.get("passage") or {}).get("section") or "").casefold()
    matches: list[tuple[int, int, str, dict[str, Any]]] = []
    for passage_index, passage in enumerate(passages):
        if str(passage.get("section") or "").casefold() != original_section:
            continue
        text = clean_text(str(passage.get("text") or ""))
        for sentence_index, sentence in enumerate(re.split(r"(?<=[.!?])\s+", text)):
            normalized = _normalise_place_name(sentence)
            if name_norm not in normalized:
                continue
            cleaned = re.sub(r"^(?:[-*•]\s*)+", "", sentence.strip())
            cleaned = re.sub(rf"^{re.escape(name)}\s*[—–:-]\s*", "", cleaned, flags=re.IGNORECASE)
            excerpt = qualify(cleaned)
            if excerpt:
                overlap = len(set(name_norm.split()) & set(normalized.split()))
                matches.append((-overlap, passage_index * 10000 + sentence_index, excerpt, passage))
    if not matches:
        return "", item.get("passage") or {}
    _, _, excerpt, passage = min(matches, key=lambda value: (value[0], value[1]))
    return excerpt, passage


def _normalise_excerpt(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _clean_excerpt(value).casefold()).strip()


def _valid_excerpt(value: str) -> bool:
    text = clean_text(value)
    words = re.findall(r"[A-Za-z0-9]+", text)
    if len(words) < 6:
        return False
    tokens = re.findall(r"[^A-Za-z0-9\s]+|\S+", text)
    dash_colon_tokens = sum(
        1 for token in tokens
        if "-" in token or "–" in token or "—" in token or ":" in token
    )
    if tokens and dash_colon_tokens / len(tokens) > 0.25:
        return False
    if text[:80].count(" - ") >= 3:
        return False
    return True


def _skip_item(name: str, description: str) -> bool:
    folded_name = name.casefold()
    if any(re.search(rf"\b{re.escape(word)}\b", folded_name) for word in EVENT_WORDS):
        return True

    first_sentence = re.split(r"[.!?]", description, maxsplit=1)[0].casefold()
    first_word = first_sentence.strip().split(" ", 1)[0].strip(".,;:")
    if first_word in CONNECTIVE_STARTS:
        return True
    has_event_word = any(
        re.search(rf"\b{re.escape(word)}\b", first_sentence)
        for word in EVENT_WORDS
    )
    if has_event_word:
        return True
    has_date_language = (
        any(re.search(rf"\b{month}\b", first_sentence) for month in MONTH_NAMES)
        or "annually" in first_sentence
        or "every year" in first_sentence
        or re.search(r"\bheld\b", first_sentence) is not None
    )
    if has_event_word and has_date_language:
        return True

    has_non_visit_word = any(
        re.search(rf"\b{re.escape(word)}\b", folded_name)
        for word in NON_VISIT_WORDS
    )
    has_place_word = any(
        re.search(rf"\b{re.escape(word)}\b", folded_name)
        for word in PLACE_WORDS
    )
    return bool(has_non_visit_word and not has_place_word)


def excerpt_for_stop(name: str, passage: dict[str, Any], city: str) -> str:
    """Return a short description for a stop from its supporting passage."""
    for item in _passage_items(passage, 0, city):
        if item["name"].casefold() == name.casefold():
            return _truncate_excerpt(item["description"])
    return _truncate_excerpt(str(passage.get("text") or ""))


class FakeModel:
    """A local prompt responder that only names stops found in supplied passages."""

    def __init__(self, request: dict[str, Any]):
        self.request = dict(request)
        self.passages: list[dict[str, Any]] = []
        self.costs: dict[str, Any] = {}
        self.weather: dict[str, Any] = {}
        self.candidates: list[dict[str, Any]] = []

    def set_passages(
        self, passages: list[dict[str, Any]], primary_count: int | None = None
    ) -> None:
        self.passages = list(passages)
        self.primary_count = len(passages) if primary_count is None else primary_count

    def set_costs(self, costs: dict[str, Any]) -> None:
        self.costs = dict(costs)

    def set_weather(self, weather: dict[str, Any]) -> None:
        self.weather = dict(weather)

    def set_candidates(self, candidates: list[dict[str, Any]]) -> None:
        self.candidates = [dict(candidate) for candidate in candidates]

    def __call__(self, prompt: str) -> str:
        if "Parse the user's trip request" in prompt:
            return json.dumps(self.request, ensure_ascii=False)
        return self._itinerary()

    def _itinerary(self) -> str:
        city = str(self.request["destination"])
        days = int(self.request["days"])
        style = str(self.request.get("style", "relaxed"))
        interests = [str(value).casefold() for value in self.request.get("interests", [])]
        avoid = [str(value) for value in self.request.get("avoid", [])]
        diet = str(self.request.get("diet") or "any")
        with_children = bool(self.request.get("with_children"))
        food_interest = any(
            word in " ".join(interests)
            for word in ("food", "eat", "restaurant", "cuisine", "dining")
        )
        slots = TIME_SLOTS.get(style, TIME_SLOTS["relaxed"])
        start_date = self.request.get("start_date")
        start = date.fromisoformat(start_date) if start_date else None
        primary = _all_items(
            self.passages[:self.primary_count], city, interests=interests
        )
        target_per_day = min(len(slots), 3) if with_children else len(slots)
        target_total = days * target_per_day
        items = list(primary)
        if len(items) < target_total:
            fallback = _all_items(
                self.passages[self.primary_count:], city,
                passage_offset=self.primary_count, interests=interests
            )
            for item in fallback:
                if not any(_names_overlap(item["name"], existing["name"]) for existing in items):
                    items.append(item)
        rainy_days = {
            day_number
            for day_number in range(1, days + 1)
            if self._rainy_day(day_number, start)
        }
        items = [
            item for item in items
            if not _matches_avoid(item["name"], avoid)
        ]
        if diet == "vegetarian":
            items = [
                item for item in items
                if not (
                    _item_kind(item, interests) == "food"
                    and contains_any_word(
                        f"{item['name']} {item['description']}", MEAT_WORDS
                    )
                )
            ]
        if with_children:
            items = [
                item for item in items
                if not contains_any_word(
                    f"{item['name']} {item['description']}", NIGHTLIFE_WORDS
                )
            ]
            items.sort(key=lambda item: 0 if contains_any_word(
                f"{item['name']} {item['description']}", FAMILY_WORDS
            ) else 1)
        food_items = [item for item in items if _item_kind(item, interests) == "food"]
        day_rows = []
        stop_total = 0.0
        used_names: set[str] = set()
        remaining_items = list(items)
        assigned: dict[int, list[dict[str, Any]]] = {number: [] for number in range(1, days + 1)}
        allocation_order = sorted(range(1, days + 1), key=lambda number: (number not in rainy_days, number))
        # Give every day a non-food place first when one is available, so a
        # food-heavy interest ranking does not turn the whole morning into meals.
        for day_number in allocation_order:
            candidates = [item for item in remaining_items if _item_kind(item, interests) != "food"]
            if not candidates:
                candidates = list(remaining_items)
            if day_number in rainy_days:
                candidates.sort(key=lambda item: self._outdoor(item) is not False)
            if candidates:
                selected = candidates[0]
                assigned[day_number].append(selected)
                remaining_items.remove(selected)
        for _ in range(max(target_per_day - 1, 0)):
            for day_number in allocation_order:
                candidates = list(remaining_items)
                if day_number in rainy_days:
                    candidates.sort(key=lambda item: self._outdoor(item) is not False)
                if not candidates:
                    continue
                selected = candidates[0]
                assigned[day_number].append(selected)
                remaining_items.remove(selected)
        for day_number in range(1, days + 1):
            day_items = [
                item for item in assigned[day_number]
                if item["name"].casefold() not in used_names
            ]
            has_food = any(_item_kind(item, interests) == "food" for item in day_items)
            if food_interest and food_items and not has_food:
                other_day_names = {
                    item["name"].casefold()
                    for assigned_day, assigned_items in assigned.items()
                    if assigned_day != day_number for item in assigned_items
                }
                food_item = next(
                    (
                        item for item in food_items
                        if item["name"].casefold() not in used_names
                        and item["name"].casefold() not in other_day_names
                    ),
                    None,
                )
                if food_item is not None:
                    if len(day_items) > 1:
                        day_items[-1] = food_item
                    elif day_items:
                        day_items.append(food_item)
            day_items.sort(key=lambda item: _item_kind(item, interests) == "food")
            stops = []
            for slot_index, item in enumerate(day_items):
                time_slot = slots[slot_index]
                passage = item["passage"]
                passage_index = item["passage_index"]
                description = item["description"]
                kind = _item_kind(item, interests)
                if kind == "food":
                    time_slot = "evening"
                is_food = kind == "food"
                cost, cost_source = stop_cost(
                    {"name": item["name"], "kind": kind, "description": description, "excerpt": _truncate_excerpt(description)},
                    self.costs,
                )
                used_names.add(item["name"].casefold())
                stop_total += cost
                outdoor = self._outdoor(item)
                stops.append({
                    "name": item["name"],
                    "candidate_id": next((
                        candidate["id"] for candidate in self.candidates
                        if _normalise_place_name(candidate["name"]) == _normalise_place_name(item["name"])
                    ), None),
                    "area": _area_from_passage(description, city),
                    "time_slot": time_slot,
                    "duration_minutes": 60 if is_food else 90,
                    "est_cost_inr": cost,
                    "cost_source": cost_source,
                    "notes": "",
                    "outdoor": outdoor,
                    "passage_ids": [passage_index + 1],
                    "excerpt": _truncate_excerpt(description),
                    "kind": kind,
                })
            day_date = (start + timedelta(days=day_number - 1)).isoformat() if start else None
            day_rows.append({"day": day_number, "date": day_date, "stops": stops, "weather_note": None})
        assumptions = ["Stop costs are estimates from the city cost table."]
        if len(items) < target_total:
            assumptions.append("Limited sample content for this destination.")
        return json.dumps({
            "city": city,
            "days": day_rows,
            "total_est_cost_inr": stop_total,
            "assumptions": assumptions,
        }, ensure_ascii=False)

    def _rainy_day(self, day_number: int, start: date | None) -> bool:
        if not self.weather.get("available"):
            return False
        forecast_days = self.weather.get("days") or []
        planned_date = (start + timedelta(days=day_number - 1)).isoformat() if start else None
        if planned_date and any(item.get("date") for item in forecast_days):
            forecast = next((item for item in forecast_days if item.get("date") == planned_date), None)
        else:
            forecast = forecast_days[day_number - 1] if day_number <= len(forecast_days) else None
        return bool(forecast and forecast.get("rainy"))

    @staticmethod
    def _outdoor(item: dict[str, Any]) -> bool | None:
        if item.get("kind_override") == "food" or kind_from_section(item["passage"].get("section")) == "food":
            return False
        first_sentence = re.split(r"(?<=[.!?])\s+", item.get("description", ""), maxsplit=1)[0]
        searchable = f"{item.get('name', '')} {first_sentence}".casefold()
        contains = lambda word: re.search(rf"\b{re.escape(word)}\b", searchable) is not None
        if any(contains(word) for word in OUTDOOR_WORDS):
            return True
        if any(contains(word) for word in INDOOR_WORDS):
            return False
        return None


def create_fake_model(request: dict[str, Any]) -> FakeModel:
    return FakeModel(request)
