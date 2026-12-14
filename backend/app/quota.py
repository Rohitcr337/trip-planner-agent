"""Daily cap for actual outbound language-service requests."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_MODEL_CALLS_PER_DAY = 15
DEFAULT_DAILY_TOKEN_BUDGET = 200000
PER_USER_DAILY_CALLS = int(os.getenv("PER_USER_DAILY_CALLS", "5"))
DEFAULT_PARSE_CALLS_PER_USER_PER_DAY = 10
DEFAULT_ASK_CALLS_PER_USER_PER_DAY = 10
CACHE_DIR = Path(__file__).resolve().parents[2] / "cache"
_quota_lock = threading.Lock()


def get_max_model_calls_per_day() -> int:
    raw = os.getenv("MAX_MODEL_CALLS_PER_DAY")
    if raw is None or not raw.strip():
        return MAX_MODEL_CALLS_PER_DAY
    try:
        limit = int(raw.strip())
    except ValueError as exc:
        raise ValueError("MAX_MODEL_CALLS_PER_DAY must be a positive integer.") from exc
    if limit <= 0:
        raise ValueError("MAX_MODEL_CALLS_PER_DAY must be a positive integer.")
    return limit


def get_daily_token_budget() -> int:
    """Return the daily provider-reported token budget used for planning estimates."""
    return _positive_int_env("DAILY_TOKEN_BUDGET", DEFAULT_DAILY_TOKEN_BUDGET)


class ModelCallLimitReached(RuntimeError):
    """Raised before an outbound request would exceed the daily cap."""


def _quota_path() -> Path:
    today = datetime.now(timezone.utc).date().isoformat()
    return CACHE_DIR / f"model_calls_{today}.json"


def _read_count(path: Path) -> int:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return max(0, int(content.get("count", 0)))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        logger.warning("Could not read model call counter; starting at zero: %s", exc)
        return 0


def get_model_call_count() -> int:
    with _quota_lock:
        return _read_count(_quota_path())


def limit_reached() -> bool:
    return get_model_call_count() >= get_max_model_calls_per_day()


def record_model_call() -> None:
    """Count one real outbound attempt, raising when the daily cap is reached."""
    with _quota_lock:
        path = _quota_path()
        count = _read_count(path)
        if count >= get_max_model_calls_per_day():
            raise ModelCallLimitReached("Daily model call limit reached. Try again tomorrow.")
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"count": count + 1}), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not persist model call counter: %s", exc)
            raise RuntimeError("Model call limit could not be checked. Please retry later.") from exc


class UserModelCallLimitReached(RuntimeError):
    """Raised when an authenticated user reaches the daily planning cap."""


def record_user_model_call(user_id: int) -> int:
    """Reserve one live planning call and return the user's remaining allowance."""
    today = datetime.now(timezone.utc).date().isoformat()
    from backend.app.db import connect

    with connect() as connection:
        row = connection.execute(
            "SELECT call_count FROM user_daily_calls WHERE user_id = ? AND call_date = ?",
            (user_id, today),
        ).fetchone()
        if row is not None and row["call_count"] >= PER_USER_DAILY_CALLS:
            raise UserModelCallLimitReached(
                "Daily planning limit reached. Try again tomorrow."
            )
        if row is None:
            connection.execute(
                "INSERT INTO user_daily_calls(user_id, call_date, call_count) VALUES (?, ?, 1)",
                (user_id, today),
            )
            count = 1
        else:
            count = row["call_count"] + 1
            connection.execute(
                "UPDATE user_daily_calls SET call_count = ? WHERE user_id = ? AND call_date = ?",
                (count, user_id, today),
            )
        connection.commit()
        return max(0, PER_USER_DAILY_CALLS - count)


def _positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        limit = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer.") from exc
    if limit <= 0:
        raise ValueError(f"{name} must be a positive integer.") from None
    return limit


def _reserve_user_daily_call(table: str, user_id: int, limit: int, limit_message: str) -> int:
    today = datetime.now(timezone.utc).date().isoformat()
    from backend.app.db import connect

    with _quota_lock:
        with connect() as connection:
            row = connection.execute(
                f"SELECT call_count FROM {table} WHERE user_id = ? AND call_date = ?",
                (user_id, today),
            ).fetchone()
            count = int(row["call_count"]) if row else 0
            if count >= limit:
                raise UserModelCallLimitReached(limit_message)
            count += 1
            connection.execute(
                f"""INSERT INTO {table}(user_id, call_date, call_count)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id, call_date) DO UPDATE SET call_count = excluded.call_count""",
                (user_id, today, count),
            )
            connection.commit()
        return max(0, limit - count)


def get_parse_calls_per_user_per_day() -> int:
    return _positive_int_env("PARSE_CALLS_PER_USER_PER_DAY", DEFAULT_PARSE_CALLS_PER_USER_PER_DAY)


def reserve_user_parse_call(user_id: int) -> int:
    """Count one model-assisted parse and return the user's remaining daily allowance."""
    limit = get_parse_calls_per_user_per_day()
    return _reserve_user_daily_call(
        "user_daily_parse_calls",
        user_id,
        limit,
        "Daily trip description limit reached. Please fill the remaining fields manually.",
    )


def get_ask_calls_per_user_per_day() -> int:
    return _positive_int_env("ASK_CALLS_PER_USER_PER_DAY", DEFAULT_ASK_CALLS_PER_USER_PER_DAY)


def reserve_user_ask_call(user_id: int) -> int:
    """Count one model-assisted guide question and return the user's remaining daily allowance."""
    limit = get_ask_calls_per_user_per_day()
    return _reserve_user_daily_call(
        "user_daily_ask_calls",
        user_id,
        limit,
        "Daily guide question limit reached. Showing guide excerpts instead.",
    )


def get_multi_runs_per_user_per_day() -> int:
    return _positive_int_env("MULTI_RUNS_PER_USER_PER_DAY", 2)


def reserve_user_multi_run(user_id: int) -> int:
    """Count one team-review planning run and return the user's remaining daily allowance."""
    limit = get_multi_runs_per_user_per_day()
    return _reserve_user_daily_call(
        "user_daily_multi_runs",
        user_id,
        limit,
        "Daily team review limit reached. Please use standard planning.",
    )
