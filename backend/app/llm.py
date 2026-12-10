"""
llm.py — single entry point for all model calls.

ask(prompt, model) hashes model+prompt, checks cache/<hash>.json,
returns the cached text if present ("cache hit"), otherwise calls
the Google Gemini API via the google-genai SDK (HTTP, not gRPC),
persists the response, and returns it.

All model calls in this project MUST go through ask().

Timeout: configurable per attempt (60 seconds by default).
Retries: at most 1 retry on timeouts and 2 retries on 5xx server errors.
         Client errors (4xx, including 400, 401, 403, 404, 429) are NOT retried
         and raise immediately with status and retry delay (for 429).
"""
import hashlib
import json
import os
import re
import threading
import time
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

import httpx
from google import genai
from google.genai import errors, types
from dotenv import load_dotenv
from backend.app.quota import ModelCallLimitReached, record_model_call

load_dotenv()

# ── Configuration ────────────────────────────────────────────────────────────
class ModelUnavailableError(RuntimeError):
    """Raised when the LLM service is unavailable, times out, or fails client/server checks."""

    def __init__(self, message: str, diagnostic: str = ""):
        super().__init__(message)
        self.diagnostic = diagnostic


_DEFAULT_MODEL = os.getenv("LLM_MODEL", "gemini-1.5-flash")
_CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "cache")

_MAX_RETRIES = 2       # number of retry attempts after the first failure
DEFAULT_TIMEOUT_SECONDS = 60.0
MIN_TIMEOUT_SECONDS = 5.0
MAX_TIMEOUT_SECONDS = 180.0
DEFAULT_TOTAL_BUDGET_SECONDS = 120.0
MIN_TOTAL_BUDGET_SECONDS = 10.0
MAX_TOTAL_BUDGET_SECONDS = 600.0
DEFAULT_PROVIDER_COOLDOWN_SECONDS = 300.0
DEFAULT_MAX_RATE_LIMIT_WAIT_SECONDS = 30.0
MIN_MAX_RATE_LIMIT_WAIT_SECONDS = 0.0
MAX_MAX_RATE_LIMIT_WAIT_SECONDS = 120.0
DEFAULT_SECONDARY_MIN_INTERVAL_SECONDS = 0.0
MIN_SECONDARY_MIN_INTERVAL_SECONDS = 0.0
MAX_SECONDARY_MIN_INTERVAL_SECONDS = 300.0
_PROVIDER_FAILURE_STREAKS: dict[str, int] = {}
_PROVIDER_COOLDOWNS: dict[str, float] = {}
_PROVIDER_STATE_LOCK = threading.Lock()
_SECONDARY_LAST_CALL_TIME: float | None = None
_TOKEN_USAGE: ContextVar[dict[str, int] | None] = ContextVar("token_usage", default=None)
_TOKEN_TOTAL: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
_TOKEN_TOTAL_LOCK = threading.Lock()
_LAST_CALL_DIAGNOSTICS: ContextVar[list[dict[str, Any]]] = ContextVar(
    "last_call_diagnostics", default=[]
)
_LAST_MODEL_TEXT: ContextVar[str | None] = ContextVar("last_model_text", default=None)
_PENDING_CACHE_ENTRY: ContextVar[dict[str, Any] | None] = ContextVar(
    "pending_cache_entry", default=None
)
_LAST_CACHE_HIT_PATH: ContextVar[str | None] = ContextVar("last_cache_hit_path", default=None)
_LAST_MODEL_INFO: ContextVar[dict[str, str] | None] = ContextVar("last_model_info", default=None)


def last_token_usage() -> dict[str, int] | None:
    """Return the token usage from the last model call, if available."""
    usage = _TOKEN_USAGE.get()
    return dict(usage) if usage else None


def reset_token_usage() -> None:
    """Clear the running provider-reported token totals before a new measurement."""
    _TOKEN_USAGE.set(None)
    with _TOKEN_TOTAL_LOCK:
        _TOKEN_TOTAL["prompt_tokens"] = 0
        _TOKEN_TOTAL["completion_tokens"] = 0


def total_token_usage() -> dict[str, int]:
    """Return provider-reported tokens summed across calls since the last reset."""
    with _TOKEN_TOTAL_LOCK:
        return dict(_TOKEN_TOTAL)


def _usage_int(value: Any) -> int:
    """Keep only genuine integers; test doubles and missing fields become zero."""
    return value if type(value) is int else 0


def _gemini_usage(response: Any) -> dict[str, int] | None:
    metadata = getattr(response, "usage_metadata", None)
    if not metadata:
        return None
    return {
        "prompt_tokens": _usage_int(getattr(metadata, "prompt_token_count", None)),
        "completion_tokens": _usage_int(getattr(metadata, "candidates_token_count", None)),
    }


def _openai_usage(data: dict[str, Any]) -> dict[str, int] | None:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    return {
        "prompt_tokens": _usage_int(usage.get("prompt_tokens")),
        "completion_tokens": _usage_int(usage.get("completion_tokens")),
    }


def _record_token_usage(usage: dict[str, int] | None) -> None:
    """Store the last call's usage and add it to the running total."""
    if not usage:
        _TOKEN_USAGE.set(None)
        return
    normalized = {
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
    }
    _TOKEN_USAGE.set(normalized)
    with _TOKEN_TOTAL_LOCK:
        _TOKEN_TOTAL["prompt_tokens"] += normalized["prompt_tokens"]
        _TOKEN_TOTAL["completion_tokens"] += normalized["completion_tokens"]


def last_call_diagnostics() -> list[dict[str, Any]]:
    return [dict(attempt) for attempt in _LAST_CALL_DIAGNOSTICS.get()]


def last_model_info() -> dict[str, str] | None:
    info = _LAST_MODEL_INFO.get()
    return dict(info) if info else None


def reset_call_diagnostics() -> None:
    _LAST_CALL_DIAGNOSTICS.set([])
    _LAST_MODEL_TEXT.set(None)
    _PENDING_CACHE_ENTRY.set(None)
    _LAST_CACHE_HIT_PATH.set(None)
    _LAST_MODEL_INFO.set(None)


def commit_response_cache() -> None:
    entry = _PENDING_CACHE_ENTRY.get()
    if entry is not None:
        _save_response(**entry)
    _PENDING_CACHE_ENTRY.set(None)
    _LAST_CACHE_HIT_PATH.set(None)


def discard_response_cache() -> None:
    cached_path = _LAST_CACHE_HIT_PATH.get()
    if cached_path and os.path.exists(cached_path):
        try:
            os.remove(cached_path)
        except OSError:
            pass
    _PENDING_CACHE_ENTRY.set(None)
    _LAST_CACHE_HIT_PATH.set(None)


def last_model_text() -> str | None:
    return _LAST_MODEL_TEXT.get()


def mark_last_call_outcome(outcome: str) -> str:
    attempts = last_call_diagnostics()
    if attempts:
        attempts[-1]["outcome"] = outcome
        _LAST_CALL_DIAGNOSTICS.set(attempts)
    return format_call_diagnostics(attempts)


def format_call_diagnostics(attempts: list[dict[str, Any]] | None = None) -> str:
    attempts = attempts if attempts is not None else last_call_diagnostics()
    if not attempts:
        return "No model provider call was made."
    return "; ".join(
        f"{item['provider']} {item['outcome']} ({item['seconds']:.2f} seconds)"
        for item in attempts
    )


def _record_attempt(
    attempts: list[dict[str, Any]],
    provider: str,
    outcome: str,
    started: float,
    usage: dict[str, int] | None = None,
) -> None:
    entry: dict[str, Any] = {
        "provider": provider,
        "outcome": outcome,
        "seconds": max(0.0, time.perf_counter() - started),
    }
    if usage:
        entry["usage"] = {
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
        }
    attempts.append(entry)
    _LAST_CALL_DIAGNOSTICS.set(attempts)


def _cache_path(key: str) -> str:
    os.makedirs(_CACHE_DIR, exist_ok=True)
    return os.path.join(_CACHE_DIR, f"{key}.json")


def _hash(
    prompt: str,
    model: str,
    provider: str = "gemini",
    json_mode: bool = False,
) -> str:
    payload = json.dumps(
        {
            "provider": provider,
            "model": model,
            "prompt": prompt,
            "json_mode": bool(json_mode),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _timeout_seconds(name: str) -> float:
    raw = _clean_env_value(os.getenv(name))
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        seconds = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be between 5 and 180 seconds.") from exc
    if not MIN_TIMEOUT_SECONDS <= seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"{name} must be between 5 and 180 seconds.")
    return seconds


def _secondary_tuning() -> dict[str, Any]:
    effort = _clean_env_value(os.getenv("SECONDARY_LLM_REASONING_EFFORT")).lower()
    if effort and effort not in {"low", "medium", "high"}:
        raise ValueError("SECONDARY_LLM_REASONING_EFFORT must be low, medium, or high.")
    raw_tokens = _clean_env_value(os.getenv("SECONDARY_LLM_MAX_TOKENS"))
    max_tokens = None
    if raw_tokens:
        try:
            max_tokens = int(raw_tokens)
        except ValueError as exc:
            raise ValueError("SECONDARY_LLM_MAX_TOKENS must be a positive integer.") from exc
        if max_tokens <= 0:
            raise ValueError("SECONDARY_LLM_MAX_TOKENS must be a positive integer.")
    return {"reasoning_effort": effort or None, "max_tokens": max_tokens}


def _provider_order() -> tuple[str, ...]:
    raw = _clean_env_value(os.getenv("LLM_PROVIDER_ORDER")) or "primary,secondary"
    order = tuple(item.strip().lower() for item in raw.split(",") if item.strip())
    if not order or len(order) > 2 or len(set(order)) != len(order) or any(
        item not in {"primary", "secondary"} for item in order
    ):
        raise ValueError("LLM_PROVIDER_ORDER must be primary,secondary, secondary,primary, primary, or secondary.")
    return order


def _bounded_seconds(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = _clean_env_value(os.getenv(name))
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be between {minimum:g} and {maximum:g} seconds.") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum:g} and {maximum:g} seconds.")
    return value


def _provider_cooldown_seconds() -> float:
    raw = _clean_env_value(os.getenv("PROVIDER_COOLDOWN_SECONDS"))
    if not raw:
        return DEFAULT_PROVIDER_COOLDOWN_SECONDS
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("PROVIDER_COOLDOWN_SECONDS must be zero or a positive number.") from exc
    if value < 0:
        raise ValueError("PROVIDER_COOLDOWN_SECONDS must be zero or a positive number.")
    return value


def _max_rate_limit_wait_seconds() -> float:
    """Return the maximum time to wait for a 429 rate limit response."""
    raw = _clean_env_value(os.getenv("MAX_RATE_LIMIT_WAIT_SECONDS"))
    if not raw:
        return DEFAULT_MAX_RATE_LIMIT_WAIT_SECONDS
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("MAX_RATE_LIMIT_WAIT_SECONDS must be between 0 and 120 seconds.") from exc
    if not MIN_MAX_RATE_LIMIT_WAIT_SECONDS <= value <= MAX_MAX_RATE_LIMIT_WAIT_SECONDS:
        raise ValueError("MAX_RATE_LIMIT_WAIT_SECONDS must be between 0 and 120 seconds.")
    return value


def _secondary_min_interval_seconds() -> float:
    """Return the minimum gap between secondary provider calls."""
    raw = _clean_env_value(os.getenv("SECONDARY_LLM_MIN_INTERVAL_SECONDS"))
    if not raw:
        return DEFAULT_SECONDARY_MIN_INTERVAL_SECONDS
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("SECONDARY_LLM_MIN_INTERVAL_SECONDS must be between 0 and 300 seconds.") from exc
    if not MIN_SECONDARY_MIN_INTERVAL_SECONDS <= value <= MAX_SECONDARY_MIN_INTERVAL_SECONDS:
        raise ValueError("SECONDARY_LLM_MIN_INTERVAL_SECONDS must be between 0 and 300 seconds.")
    return value


def _enforce_secondary_interval() -> float:
    """Sleep so consecutive secondary calls stay at least the configured gap apart."""
    global _SECONDARY_LAST_CALL_TIME
    interval = _secondary_min_interval_seconds()
    now = time.monotonic()
    with _PROVIDER_STATE_LOCK:
        last = _SECONDARY_LAST_CALL_TIME
        wait = interval - (now - last) if last is not None and interval > 0 else 0.0
    if wait > 0:
        time.sleep(wait)
    with _PROVIDER_STATE_LOCK:
        _SECONDARY_LAST_CALL_TIME = time.monotonic()
    return max(0.0, wait)


def _rate_limit_wait_seconds(
    exc: Exception, *, max_wait: float, retries_used: int, deadline: float
) -> float | None:
    """Seconds to wait before one retry on a short rate limit, or None to fail."""
    if retries_used >= 1 or max_wait <= 0:
        return None
    delay = _parse_retry_delay_seconds(_extract_retry_delay(exc))
    if delay is None or delay > max_wait:
        return None
    wait = delay + 1.0
    if time.monotonic() + wait > deadline:
        return None
    return wait


def _cooldown_remaining(provider: str) -> float:
    now = time.monotonic()
    with _PROVIDER_STATE_LOCK:
        until = _PROVIDER_COOLDOWNS.get(provider)
        if until is None or until <= now:
            _PROVIDER_COOLDOWNS.pop(provider, None)
            if until is not None:
                _PROVIDER_FAILURE_STREAKS.pop(provider, None)
            return 0.0
        return until - now


def _record_provider_success(provider: str) -> None:
    with _PROVIDER_STATE_LOCK:
        _PROVIDER_FAILURE_STREAKS.pop(provider, None)
        _PROVIDER_COOLDOWNS.pop(provider, None)


def _record_provider_failure(provider: str, other_configured: bool, cooldown: float) -> bool:
    """Count a transient failure and cool the provider after its second failure."""
    if not other_configured or cooldown <= 0:
        return False
    with _PROVIDER_STATE_LOCK:
        streak = _PROVIDER_FAILURE_STREAKS.get(provider, 0) + 1
        _PROVIDER_FAILURE_STREAKS[provider] = streak
        if streak < 2:
            return False
        _PROVIDER_COOLDOWNS[provider] = time.monotonic() + cooldown
        _PROVIDER_FAILURE_STREAKS[provider] = 0
        return True


def _get_status_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    resp = getattr(exc, "response", None)
    if resp and hasattr(resp, "status_code") and isinstance(resp.status_code, int):
        return resp.status_code
    return None


def _get_status_text(exc: Exception) -> str:
    status = getattr(exc, "status", None)
    if status:
        return str(status)
    code = _get_status_code(exc)
    if code:
        return f"HTTP {code}"
    return "UNKNOWN_STATUS"


def _get_request_path(exc: Exception, base_url: str) -> str:
    try:
        request = getattr(exc, "request", None)
        url = getattr(request, "url", None)
        path = getattr(url, "path", None)
    except Exception:
        path = None
    if isinstance(path, str) and path:
        return path
    base_path = urlsplit(base_url).path.rstrip("/")
    return f"{base_path}/chat/completions"


def _clean_env_value(value: str | None) -> str:
    cleaned = (value or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in "\"'":
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _extract_retry_delay(exc: Exception) -> str | None:
    """Extract retry delay string from response headers, RetryInfo details, or message."""
    # 1. From response headers (retry-after)
    resp = getattr(exc, "response", None)
    if resp and hasattr(resp, "headers"):
        headers = resp.headers
        ra = headers.get("retry-after") or headers.get("Retry-After")
        if ra:
            return str(ra)

    # 2. From details (e.g. google.rpc.RetryInfo)
    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        sub_details = (
            details.get("error", {}).get("details")
            or details.get("details")
            or []
        )
        if isinstance(sub_details, list):
            for item in sub_details:
                if isinstance(item, dict) and "retryDelay" in item:
                    return str(item["retryDelay"])

    # 3. From message regex, e.g. "retry in 18s" or "retry after 18.2s"
    msg = str(getattr(exc, "message", None) or exc)
    m = re.search(r"retry (?:in|after) ([0-9]+(?:\.[0-9]+)?s?)", msg, re.IGNORECASE)
    if m:
        return m.group(1)

    return None


def _parse_retry_delay_seconds(delay_str: str | None) -> float | None:
    """Parse a retry delay string into seconds. Returns None if unparseable."""
    if not delay_str:
        return None
    delay_str = delay_str.strip()
    # Handle formats like "19s", "19.5s", "19", "19.5"
    if delay_str.endswith("s"):
        delay_str = delay_str[:-1]
    try:
        return float(delay_str)
    except ValueError:
        return None


def _is_client_error(exc: Exception) -> bool:
    if isinstance(exc, errors.ClientError):
        return True
    code = _get_status_code(exc)
    if code is not None and 400 <= code < 500:
        return True
    return False


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return True
    exc_str = str(exc).lower()
    exc_type = type(exc).__name__.lower()
    return "timeout" in exc_str or "timed out" in exc_str or "timeout" in exc_type


def _is_retryable_error(exc: Exception) -> bool:
    """Retry only on timeouts and 5xx server errors."""
    if _is_timeout_error(exc):
        return True
    if isinstance(exc, errors.ServerError):
        return True
    code = _get_status_code(exc)
    if code is not None and 500 <= code < 600:
        return True
    return False


def _call_api(
    prompt: str,
    model: str,
    api_key: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    json_mode: bool = False,
) -> str:
    """
    Make one attempt to call the Gemini API via google-genai (HTTP).
    Uses an HTTP client (no gRPC) with a bounded configurable timeout.
    Records provider-reported token usage when the response carries it.
    Raises Exception on failure.
    """
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
    )
    options = {"response_mime_type": "application/json"} if json_mode else {}
    call_kwargs: dict[str, Any] = {"model": model, "contents": prompt}
    if options:
        call_kwargs["config"] = types.GenerateContentConfig(**options)
    response = client.models.generate_content(**call_kwargs)
    _record_token_usage(_gemini_usage(response))
    return response.text


def _secondary_config() -> tuple[str, str, str] | None:
    values = (
        os.getenv("SECONDARY_LLM_BASE_URL"),
        os.getenv("SECONDARY_LLM_API_KEY"),
        os.getenv("SECONDARY_LLM_MODEL"),
    )
    cleaned = tuple(_clean_env_value(value) for value in values)
    if not all(cleaned):
        return None
    base_url, api_key, model = cleaned
    return base_url.rstrip("/"), api_key, model


def _call_secondary(
    prompt: str,
    base_url: str,
    api_key: str,
    model: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    json_mode: bool = False,
    tuning: dict[str, Any] | None = None,
) -> str:
    """Make one attempt to call a secondary OpenAI-compatible API.
    Waits out the configured minimum interval between secondary calls and
    records provider-reported token usage when the response carries it.
    Raises Exception on failure.
    """
    _enforce_secondary_interval()
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    tuning = tuning or {}
    if tuning.get("reasoning_effort"):
        payload["reasoning_effort"] = tuning["reasoning_effort"]
    if tuning.get("max_tokens") is not None:
        payload["max_completion_tokens"] = tuning["max_tokens"]
    response = httpx.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json=payload,
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content:
        raise ValueError("Secondary provider returned no text")
    _record_token_usage(_openai_usage(data))
    return content


def _save_response(path: str, provider: str, model: str, prompt: str, text: str, elapsed: float) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {"provider": provider, "model": model, "prompt": prompt, "response": text, "elapsed_s": elapsed},
            f,
            ensure_ascii=False,
            indent=2,
        )


def _exception_outcome(exc: Exception, request_path: str | None = None) -> str:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or "timeout" in type(exc).__name__.lower():
        return "timeout"
    status = _get_status_code(exc)
    if status is not None:
        path = request_path or _get_request_path(exc, "")
        return f"HTTP {status} at {path}"
    return "request failed"


def _try_secondary(
    prompt: str,
    primary_model: str,
    attempts: list[dict[str, Any]],
    *,
    defer_cache: bool = False,
    cache_enabled: bool = True,
    json_mode: bool = False,
) -> tuple[str, str, str] | None:
    config = _secondary_config()
    if config is None:
        return None
    base_url, api_key, model = config
    hostname = urlsplit(base_url).hostname or "secondary provider"
    key = _hash(prompt, model, "openai-compatible", json_mode)
    path = _cache_path(key) if cache_enabled else ""
    if cache_enabled and os.path.exists(path):
        print("cache hit")
        with open(path, encoding="utf-8") as f:
            return json.load(f)["response"], path, model
    timeout_seconds = _timeout_seconds("SECONDARY_LLM_TIMEOUT_SECONDS")
    tuning = _secondary_tuning()
    json_mode_retry = False
    timeout_retries = 0
    current_json_mode = json_mode
    while True:
        started = time.perf_counter()
        try:
            record_model_call()
            text = _call_secondary(
                prompt,
                base_url,
                api_key,
                model,
                timeout_seconds=timeout_seconds,
                json_mode=current_json_mode,
                tuning=tuning,
            )
        except ModelCallLimitReached:
            raise
        except Exception as exc:
            status = _get_status_code(exc)
            request_path = _get_request_path(exc, base_url)
            _record_attempt(
                attempts,
                f"Secondary ({hostname})",
                _exception_outcome(exc, request_path),
                started,
            )
            if status in {400, 422} and current_json_mode and not json_mode_retry:
                current_json_mode = False
                json_mode_retry = True
                continue
            if _is_timeout_error(exc) and timeout_retries < 1:
                timeout_retries += 1
                time.sleep(timeout_retries)
                continue
            if status == 413:
                raise ModelUnavailableError(
                    f"Secondary provider request too large (HTTP 413) at {request_path}.",
                    format_call_diagnostics(attempts),
                ) from None
            if status == 429:
                delay = _extract_retry_delay(exc)
                suffix = f" Retry delay: {delay}." if delay else ""
                raise ModelUnavailableError(
                    f"Secondary provider quota reached (HTTP 429) at {request_path}.{suffix}",
                    format_call_diagnostics(attempts),
                ) from None
            return None
        if not isinstance(text, str) or not text.strip():
            _record_attempt(attempts, f"Secondary ({hostname})", "empty response", started)
            _LAST_MODEL_TEXT.set(text if isinstance(text, str) else None)
            return None
        _record_attempt(attempts, f"Secondary ({hostname})", "success", started)
        _LAST_MODEL_TEXT.set(text)
        if cache_enabled:
            entry = {
                "path": path,
                "provider": "openai-compatible",
                "model": model,
                "prompt": prompt,
                "text": text,
                "elapsed": time.perf_counter() - started,
            }
            if defer_cache:
                _PENDING_CACHE_ENTRY.set(entry)
            else:
                _save_response(**entry)
        return text, path, model


def _secondary_failure_message(
    attempts: list[dict[str, Any]], secondary_config: tuple[str, str, str]
) -> str:
    base_url = secondary_config[0]
    secondary_attempt = next(
        (item for item in reversed(attempts) if item["provider"].startswith("Secondary")),
        None,
    )
    outcome = secondary_attempt["outcome"] if secondary_attempt else "request failed"
    status_match = re.match(r"HTTP (\d+)(?: at (.*))?$", outcome)
    suffix = f" (HTTP {status_match.group(1)})" if status_match else ""
    request_path = status_match.group(2) if status_match and status_match.group(2) else _get_request_path(Exception(), base_url)
    return f"Both model providers failed; secondary provider request failed{suffix} at {request_path}."


# ── Public API ────────────────────────────────────────────────────────────────

def ask(
    prompt: str,
    model: str | None = None,
    *,
    defer_cache: bool = False,
    cache_enabled: bool = True,
    json_mode: bool = False,
) -> str:
    """
    Call the LLM and return the text response.

    Checks the disk cache first; on a miss, calls the Gemini API.
    Retries timeouts once and 5xx server errors up to _MAX_RETRIES times.
    Client errors (4xx) raise immediately without retrying.

    Args:
        prompt: The full prompt string.
        model:  The Gemini model name (defaults to LLM_MODEL env var or gemini-1.5-flash).

    Returns:
        The model's text response as a plain string.

    Raises:
        RuntimeError: If LLM_API_KEY is not set, if client error occurs, or if retries fail.
    """
    attempts: list[dict[str, Any]] = []
    _LAST_CALL_DIAGNOSTICS.set(attempts)
    _LAST_MODEL_TEXT.set(None)
    _PENDING_CACHE_ENTRY.set(None)
    _LAST_CACHE_HIT_PATH.set(None)
    _LAST_MODEL_INFO.set(None)
    _TOKEN_USAGE.set(None)
    cache_enabled = cache_enabled and os.getenv("LLM_CACHE_DISABLED") != "1"
    api_key = _clean_env_value(os.getenv("LLM_API_KEY"))
    secondary = _secondary_config()
    order = _provider_order()
    chosen_model = model if model is not None else os.getenv("LLM_MODEL", _DEFAULT_MODEL)
    configured = {"primary": bool(api_key), "secondary": secondary is not None}
    if not any(configured.get(provider) for provider in order):
        if "primary" in order and not api_key:
            raise RuntimeError("LLM_API_KEY environment variable is not set.")
        raise RuntimeError("No configured model provider is enabled in LLM_PROVIDER_ORDER.")

    total_budget = _bounded_seconds(
        "LLM_TOTAL_BUDGET_SECONDS", DEFAULT_TOTAL_BUDGET_SECONDS,
        MIN_TOTAL_BUDGET_SECONDS, MAX_TOTAL_BUDGET_SECONDS,
    )
    cooldown_seconds = _provider_cooldown_seconds()
    max_rate_limit_wait_seconds = _max_rate_limit_wait_seconds()
    models = {
        "primary": chosen_model,
        "secondary": secondary[2] if secondary else "",
    }
    cache_paths = {
        provider: _cache_path(_hash(
            prompt, models[provider],
            "gemini" if provider == "primary" else "openai-compatible", json_mode,
        ))
        for provider in order if configured.get(provider) and cache_enabled
    }
    for provider in order:
        cached_path = cache_paths.get(provider)
        if cached_path and os.path.exists(cached_path):
            print("cache hit")
            with open(cached_path, encoding="utf-8") as cache_file:
                text = json.load(cache_file)["response"]
            _LAST_MODEL_TEXT.set(text if isinstance(text, str) else None)
            _LAST_CACHE_HIT_PATH.set(cached_path)
            _LAST_MODEL_INFO.set({
                "name": "gemini" if provider == "primary" else "secondary",
                "model": models[provider],
            })
            attempts.append({"provider": "Cache", "outcome": f"{provider} cached response", "seconds": 0.0})
            return text

    call_started = time.monotonic()
    deadline = call_started + total_budget
    last_error: Exception | None = None
    last_provider: str | None = None
    budget_exhausted = False

    for provider in order:
        label = "Gemini" if provider == "primary" else (
            f"Secondary ({urlsplit(secondary[0]).hostname or 'secondary provider'})"
            if secondary else "Secondary"
        )
        if not configured.get(provider):
            _record_attempt(attempts, label, "not configured", time.perf_counter())
            continue
        if time.monotonic() >= deadline:
            budget_exhausted = True
            break
        other_configured = any(
            other != provider and configured.get(other) for other in order
        )
        remaining_cooldown = _cooldown_remaining(provider) if other_configured else 0.0
        if remaining_cooldown > 0:
            _record_attempt(
                attempts, label,
                f"skipped: provider cooldown ({remaining_cooldown:.0f} seconds remain)",
                time.perf_counter(),
            )
            continue

        provider_timeout = _timeout_seconds(
            "LLM_TIMEOUT_SECONDS" if provider == "primary" else "SECONDARY_LLM_TIMEOUT_SECONDS"
        )
        tuning = _secondary_tuning() if provider == "secondary" else None
        timeout_retries = 0
        server_retries = 0
        rate_limit_retries = 0
        json_mode_retry = False
        current_json_mode = json_mode
        provider_attempts = 0
        while True:
            if time.monotonic() >= deadline:
                budget_exhausted = True
                break
            provider_attempts += 1
            started = time.perf_counter()
            try:
                record_model_call()
                if provider == "primary":
                    text = _call_api(
                        prompt, chosen_model, api_key,
                        timeout_seconds=provider_timeout,
                        json_mode=current_json_mode,
                    )
                else:
                    base_url, secondary_key, secondary_model = secondary
                    text = _call_secondary(
                        prompt, base_url, secondary_key, secondary_model,
                        timeout_seconds=provider_timeout,
                        json_mode=current_json_mode,
                        tuning=tuning,
                    )
                if not isinstance(text, str) or not text.strip():
                    _record_attempt(attempts, label, "empty response", started)
                    _LAST_MODEL_TEXT.set(text if isinstance(text, str) else None)
                    last_error = RuntimeError("empty response")
                    last_provider = provider
                    break
                _record_attempt(attempts, label, "success", started, usage=last_token_usage())
                _LAST_MODEL_TEXT.set(text)
                _LAST_MODEL_INFO.set({
                    "name": "gemini" if provider == "primary" else "secondary",
                    "model": models[provider],
                })
                _record_provider_success(provider)
                path = cache_paths.get(provider)
                if cache_enabled and path:
                    entry = {
                        "path": path,
                        "provider": "gemini" if provider == "primary" else "openai-compatible",
                        "model": models[provider],
                        "prompt": prompt,
                        "text": text,
                        "elapsed": time.perf_counter() - started,
                    }
                    if defer_cache:
                        _PENDING_CACHE_ENTRY.set(entry)
                    else:
                        _save_response(**entry)
                return text
            except ModelCallLimitReached:
                raise
            except Exception as exc:
                last_error = exc
                last_provider = provider
                request_path = (
                    f"/v1beta/models/{chosen_model}:generateContent"
                    if provider == "primary" else _get_request_path(exc, secondary[0])
                )
                outcome = _exception_outcome(exc, request_path)
                _record_attempt(attempts, label, outcome, started)
                status = _get_status_code(exc)
                if status in {400, 422} and current_json_mode and not json_mode_retry:
                    current_json_mode = False
                    json_mode_retry = True
                    continue
                if provider == "secondary" and status == 413:
                    last_error = ModelUnavailableError(
                        f"Secondary provider request too large (HTTP 413) at {request_path}.",
                        format_call_diagnostics(attempts),
                    )
                    break
                if provider == "secondary" and status == 429:
                    wait = _rate_limit_wait_seconds(
                        exc,
                        max_wait=max_rate_limit_wait_seconds,
                        retries_used=rate_limit_retries,
                        deadline=deadline,
                    )
                    if wait is not None:
                        rate_limit_retries += 1
                        time.sleep(wait)
                        continue
                    delay = _extract_retry_delay(exc)
                    suffix = f" Retry delay: {delay}." if delay else ""
                    last_error = ModelUnavailableError(
                        f"Secondary provider quota reached (HTTP 429) at {request_path}.{suffix}",
                        format_call_diagnostics(attempts),
                    )
                    break
                if provider == "primary" and status == 429:
                    wait = _rate_limit_wait_seconds(
                        exc,
                        max_wait=max_rate_limit_wait_seconds,
                        retries_used=rate_limit_retries,
                        deadline=deadline,
                    )
                    if wait is not None:
                        rate_limit_retries += 1
                        time.sleep(wait)
                        continue
                    delay = _extract_retry_delay(exc)
                    suffix = f" Retry delay: {delay}." if delay else " Retry delay not specified."
                    last_error = ModelUnavailableError(
                        f"Gemini API client error: status 429 ({_get_status_text(exc)}).{suffix}",
                        format_call_diagnostics(attempts),
                    )
                    break
                transient = _is_timeout_error(exc) or (
                    status is not None and 500 <= status <= 599
                )
                if transient and _record_provider_failure(
                    provider, other_configured, cooldown_seconds
                ):
                    _record_attempt(
                        attempts, label,
                        f"skipped: provider cooldown for {cooldown_seconds:g} seconds after consecutive failures",
                        time.perf_counter(),
                    )
                    break
                if _is_timeout_error(exc) and timeout_retries < 1:
                    timeout_retries += 1
                    time.sleep(timeout_retries)
                    continue
                if status is not None and 500 <= status <= 599:
                    if provider == "primary" and server_retries < _MAX_RETRIES:
                        server_retries += 1
                        time.sleep(server_retries)
                        continue
                    if provider == "secondary" and not other_configured and server_retries < _MAX_RETRIES:
                        server_retries += 1
                        time.sleep(server_retries)
                        continue
                break
        if budget_exhausted:
            break

    if budget_exhausted:
        message = (
            f"Model call time budget exhausted after {total_budget:g} seconds; "
            "no further provider attempts were started."
        )
    elif isinstance(last_error, ModelUnavailableError):
        message = str(last_error)
    elif last_provider == "secondary" and secondary is not None and "primary" in order:
        message = _secondary_failure_message(attempts, secondary)
    elif last_provider == "primary" and last_error is not None:
        status_code = _get_status_code(last_error)
        if _is_client_error(last_error):
            status_text = _get_status_text(last_error)
            message = f"Gemini API client error: status {status_code or '4xx'} ({status_text})."
        else:
            message = f"Gemini API call failed after {sum(item['provider'] == 'Gemini' for item in attempts)} attempts."
            if status_code:
                message += f" HTTP {status_code}."
    elif last_provider == "secondary":
        outcome = attempts[-1]["outcome"] if attempts else "request failed"
        message = f"Secondary provider request failed: {outcome}."
    else:
        message = "No configured model provider could complete the request."
    raise ModelUnavailableError(message, format_call_diagnostics(attempts)) from None
