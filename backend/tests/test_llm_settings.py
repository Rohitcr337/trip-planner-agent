"""Focused tests for runtime provider settings and structured output."""
from unittest.mock import MagicMock, patch

import httpx
import pytest
from google.genai import errors

from backend.app import llm
from backend.app.graph.nodes import _extract_json


@pytest.fixture(autouse=True)
def clear_provider_cooldowns():
    llm._PROVIDER_FAILURE_STREAKS.clear()
    llm._PROVIDER_COOLDOWNS.clear()
    llm._SECONDARY_LAST_CALL_TIME = None
    llm.reset_token_usage()


@pytest.mark.parametrize("value", ["5", "60", "180"])
def test_timeout_setting_is_read_at_call_time_and_accepts_bounds(monkeypatch, value):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", value)
    assert llm._timeout_seconds("LLM_TIMEOUT_SECONDS") == float(value)


@pytest.mark.parametrize("value", ["4", "181", "not-a-number"])
def test_timeout_setting_rejects_values_outside_bounds(monkeypatch, value):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", value)
    with pytest.raises(ValueError, match="between 5 and 180"):
        llm._timeout_seconds("LLM_TIMEOUT_SECONDS")


def test_secondary_tuning_is_omitted_unless_configured(monkeypatch):
    monkeypatch.delenv("SECONDARY_LLM_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("SECONDARY_LLM_MAX_TOKENS", raising=False)
    assert llm._secondary_tuning() == {"reasoning_effort": None, "max_tokens": None}
    monkeypatch.setenv("SECONDARY_LLM_REASONING_EFFORT", "high")
    monkeypatch.setenv("SECONDARY_LLM_MAX_TOKENS", "1200")
    assert llm._secondary_tuning() == {"reasoning_effort": "high", "max_tokens": 1200}
    with pytest.raises(ValueError, match="SECONDARY_LLM_REASONING_EFFORT"):
        monkeypatch.setenv("SECONDARY_LLM_REASONING_EFFORT", "extreme")
        llm._secondary_tuning()


def test_secondary_tuning_is_sent_only_when_configured(monkeypatch):
    monkeypatch.setenv("SECONDARY_LLM_REASONING_EFFORT", "medium")
    monkeypatch.setenv("SECONDARY_LLM_MAX_TOKENS", "800")
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    with patch("backend.app.llm.httpx.post", return_value=response) as post:
        assert llm._call_secondary(
            "prompt", "https://secondary.example/v1", "mock-key", "mock-model",
            timeout_seconds=17, tuning=llm._secondary_tuning(),
        ) == "ok"
    assert post.call_args.kwargs["timeout"] == 17
    assert post.call_args.kwargs["json"]["reasoning_effort"] == "medium"
    assert post.call_args.kwargs["json"]["max_completion_tokens"] == 800


def test_json_mode_is_part_of_cache_key():
    assert llm._hash("p", "m", "gemini", False) != llm._hash("p", "m", "gemini", True)


def test_provider_order_can_select_secondary_only(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", " secondary ")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    _enable_secondary(monkeypatch)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "backup"}}]}
    with patch("backend.app.llm.genai.Client") as primary, patch(
        "backend.app.llm.httpx.post", return_value=response
    ) as secondary:
        assert llm.ask("secondary only") == "backup"
    primary.assert_not_called()
    secondary.assert_called_once()


def test_provider_order_can_select_secondary_first(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "secondary, primary")
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    _enable_secondary(monkeypatch)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "first"}}]}
    with patch("backend.app.llm.genai.Client") as primary, patch(
        "backend.app.llm.httpx.post", return_value=response
    ) as secondary:
        assert llm.ask("order") == "first"
    primary.assert_not_called()
    secondary.assert_called_once()


def test_total_call_budget_prevents_a_late_retry(monkeypatch, tmp_path):
    class Clock:
        now = 0.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary")
    monkeypatch.setenv("LLM_TOTAL_BUDGET_SECONDS", "10")
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))

    def timeout(*args, **kwargs):
        clock.now = 10.0
        raise httpx.ReadTimeout("mock timeout")

    with patch("backend.app.llm._call_api", side_effect=timeout) as call, \
         patch("backend.app.llm.time.sleep"):
        with pytest.raises(llm.ModelUnavailableError, match="time budget exhausted"):
            llm.ask("budget")
    assert call.call_count == 1


def test_two_transient_failures_cool_provider_until_success(monkeypatch, tmp_path):
    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary,secondary")
    monkeypatch.setenv("PROVIDER_COOLDOWN_SECONDS", "300")
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    _enable_secondary(monkeypatch)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    unavailable = errors.ServerError(
        503, {"error": {"code": 503, "message": "unavailable", "status": "UNAVAILABLE"}}
    )
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "backup"}}]}
    with patch("backend.app.llm._call_api", side_effect=unavailable) as primary, \
         patch("backend.app.llm.httpx.post", return_value=response) as secondary, \
         patch("backend.app.llm.time.sleep"):
        assert llm.ask("first failure") == "backup"
        diagnostic = llm.format_call_diagnostics()
        assert "provider cooldown for 300 seconds" in diagnostic
        assert primary.call_count == 2
        assert llm.ask("during cooldown") == "backup"
        assert "skipped: provider cooldown" in llm.format_call_diagnostics()
        assert primary.call_count == 2
        clock.now += 301
        with patch("backend.app.llm._call_api", return_value="primary success"):
            assert llm.ask("provider recovers") == "primary success"
        clock.now += 301
        with patch("backend.app.llm._call_api", return_value="primary again") as recovered:
            assert llm.ask("cooldown reset") == "primary again"
        recovered.assert_called_once()
    assert secondary.call_count == 2


def test_primary_json_mode_retries_once_without_parameter(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    client = MagicMock()
    client.models.generate_content.side_effect = [
        errors.ClientError(400, {"error": {"message": "unsupported response format"}}),
        MagicMock(text='{"ok": true}'),
    ]
    with patch("backend.app.llm.genai.Client", return_value=client), \
         patch("backend.app.llm.record_model_call"):
        assert llm.ask("draft", json_mode=True) == '{"ok": true}'
    calls = client.models.generate_content.call_args_list
    assert calls[0].kwargs["config"].response_mime_type == "application/json"
    assert "config" not in calls[1].kwargs


def _http_error(status: int, headers=None):
    request = httpx.Request("POST", "https://secondary.example/v1/chat/completions")
    response = httpx.Response(status, headers=headers, request=request)
    return httpx.HTTPStatusError("mocked", request=request, response=response)


def _enable_secondary(monkeypatch):
    monkeypatch.setenv("SECONDARY_LLM_BASE_URL", "https://secondary.example/v1")
    monkeypatch.setenv("SECONDARY_LLM_API_KEY", "mock-key")
    monkeypatch.setenv("SECONDARY_LLM_MODEL", "mock-model")
    monkeypatch.setenv("SECONDARY_LLM_TIMEOUT_SECONDS", "60")


def test_secondary_json_mode_retries_without_rejected_parameter(monkeypatch, tmp_path):
    _enable_secondary(monkeypatch)
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}]}
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    with patch("backend.app.llm.record_model_call"), patch(
        "backend.app.llm.httpx.post", side_effect=[_http_error(422), response]
    ) as post:
        result = llm._try_secondary("draft", "primary", [], cache_enabled=False, json_mode=True)
    assert result[0] == '{"ok": true}'
    first_payload = post.call_args_list[0].kwargs["json"]
    second_payload = post.call_args_list[1].kwargs["json"]
    assert first_payload["response_format"] == {"type": "json_object"}
    assert "response_format" not in second_payload


@pytest.mark.parametrize(
    ("status", "headers", "message"),
    [(413, {}, "request too large"), (429, {"Retry-After": "8"}, "quota reached"),],
)
def test_secondary_size_and_quota_errors_are_clear_and_not_retried(
    monkeypatch, status, headers, message
):
    _enable_secondary(monkeypatch)
    with patch("backend.app.llm.record_model_call"), patch(
        "backend.app.llm.httpx.post", side_effect=_http_error(status, headers)
    ) as post:
        with pytest.raises(llm.ModelUnavailableError, match=message) as error:
            llm._try_secondary("draft", "primary", [], cache_enabled=False)
    assert post.call_count == 1
    if status == 429:
        assert "8" in str(error.value)
    assert "/v1/chat/completions" in str(error.value)


def test_json_extraction_accepts_fences_and_leading_text_and_reports_truncation():
    assert _extract_json('Here is the result: {"ok": true}') == {"ok": True}
    assert _extract_json('```json\n{"ok": true}\n```') == {"ok": True}
    with pytest.raises(ValueError, match="truncated"):
        _extract_json('{"ok":')


# ── Rate-limit waiting and token usage (Step 2) ──────────────────────────────

def _gemini_rate_limit(delay: str):
    return errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "quota",
                "status": "RESOURCE_EXHAUSTED",
                "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}],
            }
        },
    )


class _Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def monotonic(self):
        return self.now


@pytest.mark.parametrize(("name", "values"), [
    ("MAX_RATE_LIMIT_WAIT_SECONDS", ["0", "30", "120"]),
    ("SECONDARY_LLM_MIN_INTERVAL_SECONDS", ["0", "30", "300"]),
])
def test_new_rate_limit_settings_read_at_call_time_and_accept_bounds(monkeypatch, name, values):
    for value in values:
        monkeypatch.setenv(name, value)
        reader = {
            "MAX_RATE_LIMIT_WAIT_SECONDS": llm._max_rate_limit_wait_seconds,
            "SECONDARY_LLM_MIN_INTERVAL_SECONDS": llm._secondary_min_interval_seconds,
        }[name]
        assert reader() == float(value)


@pytest.mark.parametrize(("name", "value"), [
    ("MAX_RATE_LIMIT_WAIT_SECONDS", "121"),
    ("MAX_RATE_LIMIT_WAIT_SECONDS", "-1"),
    ("SECONDARY_LLM_MIN_INTERVAL_SECONDS", "301"),
    ("SECONDARY_LLM_MIN_INTERVAL_SECONDS", "-5"),
])
def test_new_rate_limit_settings_reject_values_outside_bounds(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        if name == "MAX_RATE_LIMIT_WAIT_SECONDS":
            llm._max_rate_limit_wait_seconds()
        else:
            llm._secondary_min_interval_seconds()


def test_short_rate_limit_waits_then_succeeds(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary")
    monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "30")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    with patch("backend.app.llm._call_api", side_effect=[_gemini_rate_limit("12s"), "recovered"]) as call, \
         patch("backend.app.llm.time.sleep") as sleeper:
        assert llm.ask("wait out a short limit") == "recovered"
    assert call.call_count == 2
    sleeper.assert_called_once_with(13.0)


def test_rate_limit_longer_than_max_wait_fails(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary")
    monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "30")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    with patch("backend.app.llm._call_api", side_effect=_gemini_rate_limit("45s")) as call, \
         patch("backend.app.llm.time.sleep") as sleeper:
        with pytest.raises(llm.ModelUnavailableError, match="429"):
            llm.ask("too long to wait")
    assert call.call_count == 1
    sleeper.assert_not_called()


def test_zero_max_wait_disables_waiting(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary")
    monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "0")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    with patch("backend.app.llm._call_api", side_effect=_gemini_rate_limit("5s")) as call, \
         patch("backend.app.llm.time.sleep") as sleeper:
        with pytest.raises(llm.ModelUnavailableError, match="429"):
            llm.ask("waiting disabled")
    assert call.call_count == 1
    sleeper.assert_not_called()


def test_rate_limit_does_not_trigger_provider_cooldown(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary,secondary")
    monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "0")
    monkeypatch.setenv("PROVIDER_COOLDOWN_SECONDS", "300")
    _enable_secondary(monkeypatch)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "backup"}}]}
    with patch("backend.app.llm._call_api", side_effect=_gemini_rate_limit("5s")) as primary, \
         patch("backend.app.llm.httpx.post", return_value=response), \
         patch("backend.app.llm.time.sleep"):
        assert llm.ask("429 falls over without cooling") == "backup"
    assert primary.call_count == 1
    assert "primary" not in llm._PROVIDER_COOLDOWNS
    assert llm._PROVIDER_FAILURE_STREAKS.get("primary", 0) == 0


def test_secondary_minimum_interval_is_enforced_in_memory(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("SECONDARY_LLM_MIN_INTERVAL_SECONDS", "10")
    monkeypatch.setattr(llm, "_SECONDARY_LAST_CALL_TIME", None)
    with patch("backend.app.llm.time.sleep") as sleeper:
        assert llm._enforce_secondary_interval() == 0.0
        sleeper.assert_not_called()
        assert llm._enforce_secondary_interval() == 10.0
    sleeper.assert_called_once_with(10.0)


def test_primary_token_usage_is_recorded(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "mock-primary")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primary")
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    metadata = MagicMock()
    metadata.prompt_token_count = 12
    metadata.candidates_token_count = 34
    response = MagicMock(text="hello", usage_metadata=metadata)
    client = MagicMock()
    client.models.generate_content.return_value = response
    with patch("backend.app.llm.genai.Client", return_value=client), \
         patch("backend.app.llm.record_model_call"):
        assert llm.ask("usage") == "hello"
    assert llm.last_token_usage() == {"prompt_tokens": 12, "completion_tokens": 34}
    assert llm.total_token_usage() == {"prompt_tokens": 12, "completion_tokens": 34}
    assert llm.last_call_diagnostics()[-1]["usage"] == {
        "prompt_tokens": 12,
        "completion_tokens": 34,
    }


def test_secondary_token_usage_is_recorded(monkeypatch, tmp_path):
    _enable_secondary(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "secondary")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path))
    response = MagicMock()
    response.json.return_value = {
        "choices": [{"message": {"content": "backup"}}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 9},
    }
    with patch("backend.app.llm.record_model_call"), \
         patch("backend.app.llm.httpx.post", return_value=response):
        assert llm.ask("usage") == "backup"
    assert llm.last_token_usage() == {"prompt_tokens": 7, "completion_tokens": 9}
    assert llm.total_token_usage() == {"prompt_tokens": 7, "completion_tokens": 9}
