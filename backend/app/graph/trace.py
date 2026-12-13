"""A short, safe trace of what each planning step and agent did.

An entry records only the step name, its kind (tool, model or code), a
one-line outcome, the seconds it took and how many model calls it made.
It never carries prompts, keys or user text beyond the request fields, so
a trace can be shown to the user and stored with a saved trip.
"""
from __future__ import annotations

from typing import Any

MODEL = "model"
TOOL = "tool"
CODE = "code"

KINDS = frozenset({MODEL, TOOL, CODE})
MAX_OUTCOME_CHARS = 160


def _text(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())[:MAX_OUTCOME_CHARS]


def _seconds(value: Any) -> float:
    try:
        return round(max(0.0, float(value)), 3)
    except (TypeError, ValueError):
        return 0.0


def _calls(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def entry(name: Any, kind: Any, outcome: Any, *, seconds: Any = 0.0, calls: Any = 0) -> dict[str, Any]:
    """Build one validated trace entry with a bounded outcome and count."""
    return {
        "name": _text(name),
        "kind": kind if kind in KINDS else CODE,
        "outcome": _text(outcome),
        "seconds": _seconds(seconds),
        "calls": _calls(calls),
    }


def record(state: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a new trace list with one entry appended."""
    return [*(state.get("trace") or []), item]


def total_calls(trace: list[dict[str, Any]] | None) -> int:
    """Sum the model calls recorded across a trace."""
    return sum(_calls(item.get("calls")) for item in (trace or []) if isinstance(item, dict))


def clean(items: Any) -> list[dict[str, Any]]:
    """Rebuild a trace from untrusted input, keeping only the known safe fields."""
    if not isinstance(items, list):
        return []
    return [
        entry(item.get("name"), item.get("kind"), item.get("outcome"),
              seconds=item.get("seconds"), calls=item.get("calls"))
        for item in items if isinstance(item, dict)
    ]
