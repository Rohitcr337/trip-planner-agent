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
_LAST_CALL_DIAGNOSTICS: ContextVar[list[dict[str, Any]]] = ContextVar(
    "last_call_diagnostics", default=[]
)
_LAST_MODEL_TEXT: ContextVar[str | None] = ContextVar("last_model_text", default=None)
_PENDING_CACHE_ENTRY: ContextVar[dict[str, Any] | None] = ContextVar(
    "pending_cache_entry", default=None
)
_LAST_CACHE_HIT_PATH: ContextVar[str | None] = ContextVar("last_cache_hit_path", default=None)


def last_call_diagnostics() -> list[dict[str, Any]]:
    return [dict(attempt) for attempt in _LAST_CALL_DIAGNOSTICS.get()]


def reset_call_diagnostics() -> None:
    _LAST_CALL_DIAGNOSTICS.set([])
    _LAST_MODEL_TEXT.set(None)
    _PENDING_CACHE_ENTRY.set(None)
    _LAST_CACHE_HIT_PATH.set(None)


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
    attempts: list[dict[str, Any]], provider: str, outcome: str, started: float
) -> None:
    attempts.append({
        "provider": provider,
        "outcome": outcome,
        "seconds": max(0.0, time.perf_counter() - started),
    })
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
    content = response.json()["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content:
        raise ValueError("Secondary provider returned no text")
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
    outcome = attempts[-1]["outcome"] if attempts else "request failed"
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
    cache_enabled = cache_enabled and os.getenv("LLM_CACHE_DISABLED") != "1"
    api_key = os.getenv("LLM_API_KEY")
    if not api_key:
        raise RuntimeError("LLM_API_KEY environment variable is not set.")

    chosen_model = model if model is not None else os.getenv("LLM_MODEL", _DEFAULT_MODEL)

    timeout_seconds = _timeout_seconds("LLM_TIMEOUT_SECONDS")
    key = _hash(prompt, chosen_model, "gemini", json_mode)
    path = _cache_path(key) if cache_enabled else ""

    secondary = _secondary_config()
    secondary_path = (
        _cache_path(_hash(prompt, secondary[2], "openai-compatible", json_mode))
        if secondary is not None and cache_enabled else None
    )

    # ── Cache hit ─────────────────────────────────────────────────────────
    cached_path = (
        path if cache_enabled and os.path.exists(path)
        else secondary_path if secondary_path and os.path.exists(secondary_path)
        else None
    )
    if cached_path is not None and os.path.exists(cached_path):
        print("cache hit")
        with open(cached_path, encoding="utf-8") as f:
            text = json.load(f)["response"]
        _LAST_MODEL_TEXT.set(text if isinstance(text, str) else None)
        _LAST_CACHE_HIT_PATH.set(cached_path)
        attempts.append({"provider": "Cache", "outcome": "cached response", "seconds": 0.0})
        return text

    # ── Live call with retries ─────────────────────────────────────────────
    text: str | None = None
    elapsed: float = 0.0

    attempt = 0
    timeout_retries = 0
    json_mode_retry = False
    current_json_mode = json_mode
    server_retries = 0
    while True:
        attempt += 1
        t0 = time.perf_counter()
        try:
            record_model_call()
            text = _call_api(
                prompt, chosen_model, api_key,
                timeout_seconds=timeout_seconds, json_mode=current_json_mode,
            )
            elapsed = time.perf_counter() - t0
            if not isinstance(text, str) or not text.strip():
                _record_attempt(attempts, "Gemini", "empty response", t0)
                _LAST_MODEL_TEXT.set(text if isinstance(text, str) else None)
                raise ModelUnavailableError(
                    "Gemini returned an empty response.", format_call_diagnostics(attempts)
                )
            _record_attempt(attempts, "Gemini", "success", t0)
            _LAST_MODEL_TEXT.set(text)
            break
        except Exception as exc:
            if isinstance(exc, ModelCallLimitReached):
                raise
            if isinstance(exc, ModelUnavailableError) and "empty response" in str(exc).lower():
                raise
            primary_path = f"/v1beta/models/{chosen_model}:generateContent"
            _record_attempt(attempts, "Gemini", _exception_outcome(exc, primary_path), t0)
            status = _get_status_code(exc)
            if status in {400, 422} and current_json_mode and not json_mode_retry:
                current_json_mode = False
                json_mode_retry = True
                continue
            # 1. 4xx Client errors: do NOT retry, raise immediately
            if _is_client_error(exc):
                code = _get_status_code(exc) or "4xx"
                status_text = _get_status_text(exc)
                if code == 429:
                    fallback = _try_secondary(
                        prompt, chosen_model, attempts,
                        defer_cache=defer_cache, cache_enabled=cache_enabled,
                        json_mode=json_mode,
                    )
                    if fallback is not None:
                        return fallback[0]
                    delay = _extract_retry_delay(exc)
                    delay_msg = f" Retry delay: {delay}." if delay else " Retry delay not specified."
                    if secondary is not None:
                        message = _secondary_failure_message(attempts, secondary)
                    else:
                        message = f"Gemini API client error: status {code} ({status_text}).{delay_msg}"
                    raise ModelUnavailableError(
                        message,
                        format_call_diagnostics(attempts),
                    ) from None
                raise ModelUnavailableError(
                    f"Gemini API client error: status {code} ({status_text}).",
                    format_call_diagnostics(attempts),
                ) from None

            # 2. Check if error is retryable (timeout or 5xx server error)
            if not _is_retryable_error(exc):
                raise ModelUnavailableError(
                    "Gemini API error (non-retryable).", format_call_diagnostics(attempts)
                ) from None

            # 3. Retryable error (timeout or 5xx): retry up to _MAX_RETRIES
            if _is_timeout_error(exc) and timeout_retries < 1:
                timeout_retries += 1
                time.sleep(timeout_retries)
                continue
            if status is not None and 500 <= status <= 599 and server_retries < _MAX_RETRIES:
                server_retries += 1
                time.sleep(server_retries)
                continue
            if status is None and not _is_timeout_error(exc) and server_retries < _MAX_RETRIES:
                server_retries += 1
                time.sleep(server_retries)
                continue
            else:
                fallback = _try_secondary(
                    prompt, chosen_model, attempts,
                    defer_cache=defer_cache, cache_enabled=cache_enabled,
                    json_mode=json_mode,
                )
                if fallback is not None:
                    return fallback[0]
                if secondary is not None:
                    message = _secondary_failure_message(attempts, secondary)
                else:
                    code = _get_status_code(exc)
                    status = f" HTTP {code}." if code else "."
                    message = f"Gemini API call failed after {attempt} attempts.{status}"
                raise ModelUnavailableError(
                    message,
                    format_call_diagnostics(attempts),
                ) from None

    if cache_enabled:
        entry = {
            "path": path,
            "provider": "gemini",
            "model": chosen_model,
            "prompt": prompt,
            "text": text,
            "elapsed": elapsed,
        }
        if defer_cache:
            _PENDING_CACHE_ENTRY.set(entry)
        else:
            _save_response(**entry)

    return text
