"""Team-review settings, read at call time and validated."""
from __future__ import annotations

import os


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number.") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return value


def review_agent_max_steps() -> int:
    return _int_env("REVIEW_AGENT_MAX_STEPS", 3, 2, 6)


def multi_max_proposals_per_agent() -> int:
    return _int_env("MULTI_MAX_PROPOSALS_PER_AGENT", 3, 1, 6)


def multi_review_policy() -> str:
    value = (os.getenv("MULTI_REVIEW_POLICY") or "always").strip().lower()
    if value not in {"always", "when_needed"}:
        raise ValueError("MULTI_REVIEW_POLICY must be always or when_needed.")
    return value


def editor_max_steps() -> int:
    return _int_env("EDITOR_MAX_STEPS", 6, 3, 10)


def multi_token_budget() -> int:
    return _int_env("MULTI_TOKEN_BUDGET", 40000, 1, 10_000_000)


def multi_time_budget_seconds() -> float:
    raw = (os.getenv("MULTI_TIME_BUDGET_SECONDS") or "").strip()
    if not raw:
        return 360.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("MULTI_TIME_BUDGET_SECONDS must be a positive number.") from exc
    if not 1.0 <= value <= 3600.0:
        raise ValueError("MULTI_TIME_BUDGET_SECONDS must be between 1 and 3600.")
    return value


def multi_runs_per_user_per_day() -> int:
    return _int_env("MULTI_RUNS_PER_USER_PER_DAY", 2, 1, 100)
