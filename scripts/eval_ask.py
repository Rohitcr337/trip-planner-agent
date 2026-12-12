"""Measure guide Q&A answer modes without calling a model."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.guide_qa import ASK_TOP_K, extractive_answer
from backend.app.retrieve import INDEX_DIR, retrieve

DEFAULT_CASES_PATH = ROOT / "backend" / "tests" / "ask_cases.json"
INDEX_FILES = ("vectorizer.joblib", "vectors.npz", "metadata.json")


def _cases_path(filename: str | None) -> Path:
    if not filename:
        return DEFAULT_CASES_PATH
    path = Path(filename)
    return path if path.is_absolute() else ROOT / "backend" / "tests" / path


def index_present() -> bool:
    return all((INDEX_DIR / filename).is_file() for filename in INDEX_FILES)


def _keyword_hit(answer: str, keywords: list[str]) -> bool:
    folded = answer.casefold()
    return any(keyword.casefold() in folded for keyword in keywords)


def evaluate(
    cases: list[dict[str, Any]],
    passage_provider: Callable[[dict[str, Any]], list[dict[str, Any]]],
    *,
    use_lexicon: bool,
) -> dict[str, Any]:
    rows = []
    for case in cases:
        passages = passage_provider(case)
        answer, _citations, mode, _hint = extractive_answer(
            case["question"],
            passages,
            case.get("destination", ""),
            use_lexicon=use_lexicon,
        )
        keywords = list(case.get("keywords") or [])
        answered = mode in {"answered", "closest"}
        hit = answered and bool(keywords) and _keyword_hit(answer, keywords)
        rows.append({
            "id": case.get("id", case.get("question", "")),
            "question": case.get("question", ""),
            "expect": case.get("expect", "answered"),
            "mode": mode,
            "answer": answer,
            "keywords": keywords,
            "keyword_hit": hit,
            "answered": answered,
        })

    total = len(rows)
    not_covered = sum(row["mode"] == "not_covered" for row in rows)
    answered_or_closest = sum(row["answered"] for row in rows)
    keyword_hits = sum(row["keyword_hit"] for row in rows)
    wrong = sum(row["answered"] and not row["keyword_hit"] for row in rows)
    answerable = [row for row in rows if row["expect"] != "not_covered"]
    answerable_hits = sum(row["keyword_hit"] for row in answerable)
    return {
        "rows": rows,
        "total": total,
        "not_covered": not_covered,
        "answered_or_closest": answered_or_closest,
        "keyword_hits": keyword_hits,
        "wrong": wrong,
        "answerable": len(answerable),
        "answerable_hits": answerable_hits,
        "precision": keyword_hits / total if total else 0.0,
        "wrong_rate": wrong / total if total else 0.0,
        "not_covered_rate": not_covered / total if total else 0.0,
        "answerable_hit_rate": answerable_hits / len(answerable) if answerable else 0.0,
    }


def _print_metrics(label: str, metrics: dict[str, Any]) -> None:
    print(f"{label}")
    print(
        f"  precision={metrics['precision']:.1%} "
        f"wrong-answer={metrics['wrong_rate']:.1%} "
        f"not-covered={metrics['not_covered_rate']:.1%} "
        f"answerable-hit={metrics['answerable_hit_rate']:.1%} "
        f"({metrics['keyword_hits']}/{metrics['total']} keyword hits, "
        f"{metrics['wrong']} wrong, {metrics['not_covered']} not covered)"
    )
    for row in metrics["rows"]:
        expected_hit = row["keyword_hit"] or row["mode"] == "not_covered"
        if expected_hit:
            continue
        print(f"  MISS {row['id']}: expect={row['expect']} mode={row['mode']} q={row['question']}")
        print(f"    answer: {row['answer'][:160]}")


def main(filename: str | None = None, fixture_only: bool = False) -> None:
    data = json.loads(_cases_path(filename).read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    fixture_passages = data.get("passages", []) if isinstance(data, dict) else []

    corpora = [("fixture passages", lambda case: fixture_passages)]
    if not fixture_only and index_present():
        corpora.append((
            "real index",
            lambda case: retrieve(case["destination"], case["question"], k=ASK_TOP_K),
        ))
    elif not fixture_only:
        print("real index not present; fixture-only results")

    wrong_rates = {}
    for corpus_label, provider in corpora:
        for use_lexicon in (True, False):
            lexicon_label = "lexicon=on" if use_lexicon else "lexicon=off"
            metrics = evaluate(cases, provider, use_lexicon=use_lexicon)
            _print_metrics(f"{corpus_label} {lexicon_label}", metrics)
            wrong_rates[(corpus_label, use_lexicon)] = metrics["wrong_rate"]
        on = wrong_rates[(corpus_label, True)]
        off = wrong_rates[(corpus_label, False)]
        if on > off:
            print(f"note: lexicon expansion increased the wrong-answer rate for {corpus_label}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="?", help="Optional ask case filename")
    parser.add_argument("--fixture-only", action="store_true", help="Skip the real index even when present")
    args = parser.parse_args()
    main(args.cases, fixture_only=args.fixture_only)
