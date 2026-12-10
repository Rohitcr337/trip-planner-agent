"""
Tests for llm.py — retry logic, client error handling, caching.

Covers:
- cache hit: second call returns cached response, no API call made
- cache miss: API is called via google-genai Client, response cached, text returned
- timeout & HTTP options: verify 30-second timeout configuration
- retries on timeouts: recovers on retry, or raises after max attempts
- retries on 5xx server errors: recovers on retry, or raises after max attempts
- client errors (400, 401, 403, 404, 429): do NOT retry, raise immediately
  with status code and status text; for 429, include the reported retry delay
- missing API key: RuntimeError raised before any API call
"""
import json
import os
from unittest.mock import MagicMock, patch

import httpx
import pytest
from google.genai import errors


@pytest.fixture(autouse=True)
def _disable_secondary_provider_by_default(monkeypatch):
    for name in (
        "SECONDARY_LLM_BASE_URL",
        "SECONDARY_LLM_API_KEY",
        "SECONDARY_LLM_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolate_model_quota(tmp_path, monkeypatch):
    from backend.app import quota

    monkeypatch.setattr(quota, "CACHE_DIR", tmp_path)


@pytest.fixture(autouse=True)
def clear_provider_cooldowns():
    from backend.app import llm

    llm._PROVIDER_FAILURE_STREAKS.clear()
    llm._PROVIDER_COOLDOWNS.clear()
    yield
    llm._PROVIDER_FAILURE_STREAKS.clear()
    llm._PROVIDER_COOLDOWNS.clear()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestCacheHit:
    def test_returns_cached_response_without_calling_api(self, tmp_path, monkeypatch):
        """
        When a cache file already exists, ask() must return its content
        and must NOT call the Gemini API.
        """
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        # Pre-populate cache
        prompt, model = "Hello", "gemini-1.5-flash"
        key = llm_mod._hash(prompt, model)
        cache_file = tmp_path / f"{key}.json"
        cache_file.write_text(
            json.dumps({"model": model, "prompt": prompt, "response": "cached!"}),
            encoding="utf-8",
        )

        with patch("backend.app.llm.genai.Client") as mock_client_cls:
            result = llm_mod.ask(prompt, model)

        assert result == "cached!"
        mock_client_cls.assert_not_called()

    def test_prints_cache_hit(self, tmp_path, monkeypatch, capsys):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "Hi", "gemini-1.5-flash"
        key = llm_mod._hash(prompt, model)
        (tmp_path / f"{key}.json").write_text(
            json.dumps({"response": "hi back"}), encoding="utf-8"
        )

        with patch("backend.app.llm.genai.Client"):
            llm_mod.ask(prompt, model)

        captured = capsys.readouterr()
        assert "cache hit" in captured.out


class TestCacheMiss:
    def test_calls_api_and_caches_response(self, tmp_path, monkeypatch):
        """
        On a cache miss, ask() must call the Gemini API via google-genai,
        write the result to cache/<hash>.json, and return the text.
        """
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "What is 2+2?", "gemini-1.5-flash"

        # Mock the google-genai Client
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "4"
        mock_client.models.generate_content.return_value = mock_response

        with patch("backend.app.llm.genai.Client", return_value=mock_client) as mock_client_cls:
            result = llm_mod.ask(prompt, model)

        assert result == "4"
        assert llm_mod.last_model_info() == {"name": "gemini", "model": model}

        # Client was initialized with the configured default 60s timeout.
        mock_client_cls.assert_called_once()
        call_kwargs = mock_client_cls.call_args.kwargs
        assert call_kwargs["api_key"] == "test-key"
        assert call_kwargs["http_options"].timeout == 60_000

        # generate_content was called on models
        mock_client.models.generate_content.assert_called_once_with(
            model=model,
            contents=prompt,
        )

        # Cache file must now exist
        key = llm_mod._hash(prompt, model)
        cache_file = tmp_path / f"{key}.json"
        assert cache_file.exists()
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        assert cached["response"] == "4"
        assert cached["model"] == model

    def test_second_call_uses_cache(self, tmp_path, monkeypatch):
        """Second call for the same prompt must be a cache hit (no API call)."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "Repeat", "gemini-1.5-flash"
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "once"
        mock_client.models.generate_content.return_value = mock_response

        with patch("backend.app.llm.genai.Client", return_value=mock_client):
            first = llm_mod.ask(prompt, model)
            second = llm_mod.ask(prompt, model)

        assert first == second == "once"
        assert llm_mod.last_model_info() == {"name": "gemini", "model": model}
        mock_client.models.generate_content.assert_called_once()


def test_deferred_cache_waits_for_validation_and_can_be_discarded(tmp_path, monkeypatch):
    import backend.app.llm as llm_mod

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_CACHE_DISABLED", "0")
    cache_dir = tmp_path / "responses"
    monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(cache_dir))
    client = MagicMock()
    response = MagicMock()
    response.text = "candidate response"
    client.models.generate_content.return_value = response
    with patch("backend.app.llm.genai.Client", return_value=client):
        assert llm_mod.ask("deferred", defer_cache=True) == "candidate response"
        assert list(cache_dir.glob("*.json")) == []
        llm_mod.discard_response_cache()
        assert list(cache_dir.glob("*.json")) == []

        assert llm_mod.ask("deferred", defer_cache=True) == "candidate response"
        llm_mod.commit_response_cache()

    assert len(list(cache_dir.glob("*.json"))) == 1


def test_cache_disabled_environment_skips_reads_and_writes(tmp_path, monkeypatch):
    import backend.app.llm as llm_mod

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_CACHE_DISABLED", "1")
    cache_dir = tmp_path / "responses"
    monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(cache_dir))
    client = MagicMock()
    client.models.generate_content.side_effect = [
        MagicMock(text="first response"),
        MagicMock(text="second response"),
    ]
    with patch("backend.app.llm.genai.Client", return_value=client):
        assert llm_mod.ask("no cache") == "first response"
        assert llm_mod.ask("no cache") == "second response"

    assert client.models.generate_content.call_count == 2
    assert list(cache_dir.glob("*.json")) == []


def test_invalid_intake_response_is_not_cached_and_next_call_is_fresh(tmp_path, monkeypatch):
    import backend.app.llm as llm_mod
    from backend.app.graph.nodes import intake

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_CACHE_DISABLED", "0")
    cache_dir = tmp_path / "responses"
    monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(cache_dir))
    invalid = json.dumps({
        "destination": "Goa", "days": 2, "budget": None,
        "interests": ["beach"], "style": "relaxed",
    })
    valid = json.dumps({
        "destination": "Goa", "days": 2, "budget": 5000,
        "interests": ["beach"], "style": "relaxed",
    })
    client = MagicMock()
    client.models.generate_content.side_effect = [MagicMock(text=invalid), MagicMock(text=valid)]

    with patch("backend.app.llm.genai.Client", return_value=client):
        first = intake({"user_input": {"raw": "2 days in Goa"}})
        assert "request" not in first
        assert list(cache_dir.glob("*.json")) == []
        second = intake({"user_input": {"raw": "2 days in Goa"}})

    assert second["request"]["budget"] == 5000
    assert client.models.generate_content.call_count == 2
    assert len(list(cache_dir.glob("*.json"))) == 1


def test_invalid_secondary_intake_response_is_not_cached(tmp_path, monkeypatch):
    import backend.app.llm as llm_mod
    from backend.app.graph.nodes import intake

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_CACHE_DISABLED", "0")
    _enable_secondary(monkeypatch)
    cache_dir = tmp_path / "responses"
    monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(cache_dir))
    primary = MagicMock()
    primary.models.generate_content.side_effect = errors.ClientError(
        429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
    )
    secondary = MagicMock()
    secondary.raise_for_status.return_value = None
    secondary.json.return_value = {"choices": [{"message": {"content": "not json"}}]}

    with patch("backend.app.llm.genai.Client", return_value=primary), \
         patch("backend.app.llm.httpx.post", return_value=secondary):
        result = intake({"user_input": {"raw": "2 days in Goa"}})

    assert "request" not in result
    assert list(cache_dir.glob("*.json")) == []
class TestRetryableErrors:
    def test_retries_on_timeout_and_succeeds(self, tmp_path, monkeypatch):
        """Should retry on timeout errors and succeed if a later attempt passes."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "Timeout prompt", "gemini-1.5-flash"

        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "recovered from timeout"
        mock_client.models.generate_content.side_effect = [
            httpx.ReadTimeout("Request timed out after 30s"),
            mock_response,
        ]

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            result = llm_mod.ask(prompt, model)

        assert result == "recovered from timeout"
        assert mock_client.models.generate_content.call_count == 2
        mock_sleep.assert_called_once_with(1)

    def test_retries_on_5xx_server_error_and_succeeds(self, tmp_path, monkeypatch):
        """Should retry on 5xx server errors (like 503 Service Unavailable) and succeed."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "503 prompt", "gemini-1.5-flash"

        server_err = errors.ServerError(
            503,
            {"error": {"code": 503, "message": "Service Unavailable", "status": "UNAVAILABLE"}},
        )
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "recovered from 503"
        mock_client.models.generate_content.side_effect = [server_err, mock_response]

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            result = llm_mod.ask(prompt, model)

        assert result == "recovered from 503"
        assert mock_client.models.generate_content.call_count == 2
        mock_sleep.assert_called_once_with(1)

    def test_fails_after_max_retries_on_persistent_5xx(self, tmp_path, monkeypatch):
        """Fails 3 times (initial + 2 retries) on persistent 5xx and raises RuntimeError."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        prompt, model = "Persistent 500", "gemini-1.5-flash"

        server_err = errors.ServerError(
            500,
            {"error": {"code": 500, "message": "Internal Server Error", "status": "INTERNAL"}},
        )
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = server_err

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask(prompt, model)

        err_msg = str(exc_info.value)
        assert "Gemini API call failed after 3 attempts" in err_msg
        assert "500" in err_msg
        assert mock_client.models.generate_content.call_count == 3
        assert mock_sleep.call_count == 2
        assert "Gemini HTTP 500 at /v1beta/models/gemini-1.5-flash:generateContent" in exc_info.value.diagnostic
        assert "seconds" in exc_info.value.diagnostic

    def test_timeout_diagnostic_without_secondary(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = httpx.ReadTimeout("private prompt body")
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.time.sleep"):
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("private prompt body")

        assert "timeout" in exc_info.value.diagnostic
        assert "private prompt body" not in exc_info.value.diagnostic
        assert client.models.generate_content.call_count == 2

    def test_429_diagnostic_includes_secondary_outcome(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        _enable_secondary(monkeypatch)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ClientError(
            429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
        )
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", return_value=_secondary_response()), \
             patch("backend.app.llm.time.sleep"):
            llm_mod.ask("safe request")

        diagnostic = llm_mod.format_call_diagnostics()
        assert "Gemini HTTP 429" in diagnostic
        assert "Secondary (secondary.example) success" in diagnostic
        assert "seconds" in diagnostic

    def test_empty_response_has_safe_diagnostic(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        response = MagicMock()
        response.text = ""
        client.models.generate_content.return_value = response
        with patch("backend.app.llm.genai.Client", return_value=client):
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("safe request")
        assert "Gemini empty response" in exc_info.value.diagnostic


class TestNonRetryableClientErrors:
    @pytest.mark.parametrize("status_code,status_text,msg", [
        (400, "INVALID_ARGUMENT", "Invalid argument provided"),
        (401, "UNAUTHENTICATED", "Invalid API key"),
        (403, "PERMISSION_DENIED", "Access denied"),
        (404, "NOT_FOUND", "Model not found"),
    ])
    def test_client_errors_do_not_retry_and_raise_immediately(
        self, tmp_path, monkeypatch, status_code, status_text, msg
    ):
        """4xx client errors (400, 401, 403, 404) must raise immediately without retrying."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        client_err = errors.ClientError(
            status_code,
            {"error": {"code": status_code, "message": msg, "status": status_text}},
        )
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = client_err

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("Prompt", "gemini-1.5-flash")

        err_msg = str(exc_info.value)
        assert str(status_code) in err_msg
        assert status_text in err_msg
        # Must NOT retry — called only once, no sleep
        assert mock_client.models.generate_content.call_count == 1
        mock_sleep.assert_not_called()

    def test_429_raises_immediately_with_retry_delay_from_details(self, tmp_path, monkeypatch):
        """429 Resource Exhausted must include the retry delay and, with waiting off, not retry."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "0")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        resp_json = {
            "error": {
                "code": 429,
                "message": "Resource has been exhausted (e.g. check quota).",
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.RetryInfo",
                        "retryDelay": "23.45s",
                    }
                ],
            }
        }
        client_err = errors.ClientError(429, resp_json)
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = client_err

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("Prompt", "gemini-1.5-flash")

        err_msg = str(exc_info.value)
        assert "429" in err_msg
        assert "RESOURCE_EXHAUSTED" in err_msg
        assert "23.45s" in err_msg
        assert "Gemini HTTP 429" in exc_info.value.diagnostic
        # Must NOT retry
        assert mock_client.models.generate_content.call_count == 1
        mock_sleep.assert_not_called()

    def test_429_raises_immediately_with_retry_delay_from_header(self, tmp_path, monkeypatch):
        """429 with Retry-After must include the delay and, with waiting off, not retry."""
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("MAX_RATE_LIMIT_WAIT_SECONDS", "0")
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        resp = httpx.Response(
            429,
            headers={"retry-after": "15"},
            json={"error": {"code": 429, "message": "Rate limit exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        client_err = errors.ClientError(429, resp.json(), resp)
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = client_err

        with patch("backend.app.llm.genai.Client", return_value=mock_client), \
             patch("backend.app.llm.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("Prompt", "gemini-1.5-flash")

        err_msg = str(exc_info.value)
        assert "429" in err_msg
        assert "15" in err_msg
        assert "Gemini HTTP 429" in exc_info.value.diagnostic
        assert mock_client.models.generate_content.call_count == 1
        mock_sleep.assert_not_called()


class TestMissingApiKey:
    def test_raises_runtime_error_when_key_missing(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))

        with pytest.raises(RuntimeError, match="LLM_API_KEY"):
            llm_mod.ask("anything")


def _enable_secondary(monkeypatch):
    monkeypatch.setenv("SECONDARY_LLM_BASE_URL", "https://secondary.example/v1/")
    monkeypatch.setenv("SECONDARY_LLM_API_KEY", "secondary-secret")
    monkeypatch.setenv("SECONDARY_LLM_MODEL", "compact-chat")


def _secondary_response(text="backup response"):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "choices": [{"message": {"content": text}}]
    }
    return response


class TestSecondaryProvider:
    def test_secondary_request_uses_clean_secondary_model_and_full_base_path(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setenv("SECONDARY_LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setenv("SECONDARY_LLM_BASE_URL", '  "https://api.groq.com/openai/v1/"  ')
        monkeypatch.setenv("SECONDARY_LLM_API_KEY", "  'secondary-secret'  ")
        monkeypatch.setenv("SECONDARY_LLM_MODEL", ' "openai/gpt-oss-120b" ')
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ClientError(
            429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
        )
        recorded = {}

        def record_request(url, **kwargs):
            recorded["url"] = url
            recorded["json"] = kwargs["json"]
            return _secondary_response()

        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", side_effect=record_request), \
             patch("backend.app.llm.time.sleep"):
            assert llm_mod.ask("fallback with distinct provider model", "primary-model") == "backup response"

        assert recorded["url"] == "https://api.groq.com/openai/v1/chat/completions"
        assert recorded["json"]["model"] == "openai/gpt-oss-120b"

    def test_secondary_is_off_unless_all_settings_are_present(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        monkeypatch.delenv("SECONDARY_LLM_BASE_URL", raising=False)
        monkeypatch.delenv("SECONDARY_LLM_API_KEY", raising=False)
        monkeypatch.delenv("SECONDARY_LLM_MODEL", raising=False)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ServerError(
            503, {"error": {"code": 503, "message": "down", "status": "UNAVAILABLE"}}
        )
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post") as secondary, \
             patch("backend.app.llm.time.sleep"):
            with pytest.raises(RuntimeError, match="Gemini API call failed"):
                llm_mod.ask("offline")
        secondary.assert_not_called()

    @pytest.mark.parametrize("status", [503, 429])
    def test_uses_secondary_after_primary_503_or_429(self, tmp_path, monkeypatch, status):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
        monkeypatch.setenv("SECONDARY_LLM_TIMEOUT_SECONDS", "60")
        _enable_secondary(monkeypatch)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        if status == 503:
            failure = errors.ServerError(
                status, {"error": {"code": status, "message": "unavailable", "status": "UNAVAILABLE"}}
            )
            client.models.generate_content.side_effect = failure
        else:
            client.models.generate_content.side_effect = errors.ClientError(
                status, {"error": {"code": status, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
            )
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", return_value=_secondary_response()) as post, \
             patch("backend.app.llm.time.sleep"):
            result = llm_mod.ask(f"fallback {status}")

        assert result == "backup response"
        assert llm_mod.last_model_info() == {"name": "secondary", "model": "compact-chat"}
        assert client.models.generate_content.call_count == (2 if status == 503 else 1)
        assert post.call_count == 1
        assert post.call_args.args[0] == "https://secondary.example/v1/chat/completions"
        assert post.call_args.kwargs["timeout"] == 60.0
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer secondary-secret"
        diagnostic = llm_mod.format_call_diagnostics()
        assert "Gemini HTTP" in diagnostic
        assert "Secondary (secondary.example) success" in diagnostic

    def test_both_providers_fail_without_exposing_keys_or_bodies(self, tmp_path, monkeypatch, caplog):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        _enable_secondary(monkeypatch)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ServerError(
            503,
            {"error": {"code": 503, "message": "primary-secret request body", "status": "UNAVAILABLE"}},
        )
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", side_effect=httpx.HTTPError("secondary-secret body")), \
             patch("backend.app.llm.time.sleep"):
            with pytest.raises(RuntimeError, match="Both model providers failed") as exc_info:
                llm_mod.ask("sensitive request body")
        assert "primary-secret" not in str(exc_info.value)
        assert "secondary-secret" not in str(exc_info.value)
        assert "sensitive request body" not in str(exc_info.value)
        assert "primary-secret" not in caplog.text
        assert "secondary-secret" not in caplog.text

    def test_secondary_http_error_reports_status_and_path_without_sensitive_data(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        _enable_secondary(monkeypatch)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ClientError(
            429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
        )
        request = httpx.Request("POST", "https://secondary.example/v1/chat/completions")
        response = httpx.Response(404, request=request, text="private response body")
        failure = httpx.HTTPStatusError("private request details", request=request, response=response)
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", side_effect=failure), \
             patch("backend.app.llm.time.sleep"):
            with pytest.raises(RuntimeError) as exc_info:
                llm_mod.ask("private prompt")

        message = str(exc_info.value)
        assert "HTTP 404" in message
        assert "/v1/chat/completions" in message
        assert "/v1/chat/completions" in exc_info.value.diagnostic
        assert "secondary-secret" not in message
        assert "private response body" not in message
        assert "private request details" not in message

    def test_cache_hash_includes_provider_and_model(self):
        import backend.app.llm as llm_mod

        assert llm_mod._hash("same", "model", "gemini") != llm_mod._hash("same", "model", "openai-compatible")
        assert llm_mod._hash("same", "one", "openai-compatible") != llm_mod._hash("same", "two", "openai-compatible")

    def test_secondary_fallback_result_is_cached_under_secondary_key(self, tmp_path, monkeypatch):
        import backend.app.llm as llm_mod

        monkeypatch.setenv("LLM_API_KEY", "primary-secret")
        _enable_secondary(monkeypatch)
        monkeypatch.setattr(llm_mod, "_CACHE_DIR", str(tmp_path))
        client = MagicMock()
        client.models.generate_content.side_effect = errors.ClientError(
            429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
        )
        with patch("backend.app.llm.genai.Client", return_value=client), \
             patch("backend.app.llm.httpx.post", return_value=_secondary_response()), \
             patch("backend.app.llm.time.sleep"):
            assert llm_mod.ask("cached backup") == "backup response"
        path = tmp_path / f"{llm_mod._hash('cached backup', 'compact-chat', 'openai-compatible')}.json"
        assert json.loads(path.read_text(encoding="utf-8"))["provider"] == "openai-compatible"
