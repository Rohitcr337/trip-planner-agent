"""Focused tests for runtime provider settings and structured output."""
from unittest.mock import MagicMock, patch

import httpx
import pytest
from google.genai import errors

from backend.app import llm
from backend.app.graph.nodes import _extract_json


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
    with pytest.raises(ValueError, match="Truncated JSON"):
        _extract_json('{"ok":')
