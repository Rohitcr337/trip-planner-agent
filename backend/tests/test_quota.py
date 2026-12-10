from unittest.mock import patch

import pytest

from backend.app import quota
from backend.app import llm


def test_quota_counts_real_attempts_but_not_cache_hits(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_MODEL_CALLS_PER_DAY", "2")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(quota, "CACHE_DIR", tmp_path / "quota")
    monkeypatch.setattr(quota, "MAX_MODEL_CALLS_PER_DAY", 2)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(tmp_path / "responses"))
    with patch("backend.app.llm._call_api", return_value="answer") as api:
        assert llm.ask("one", "test-model") == "answer"
        assert llm.ask("one", "test-model") == "answer"
        assert quota.get_model_call_count() == 1
        assert llm.ask("two", "test-model") == "answer"
        assert quota.get_model_call_count() == 2
        with pytest.raises(quota.ModelCallLimitReached):
            llm.ask("three", "test-model")
    assert api.call_count == 2


def test_global_daily_cap_is_read_at_call_time(monkeypatch):
    monkeypatch.setenv("MAX_MODEL_CALLS_PER_DAY", "23")
    assert quota.get_max_model_calls_per_day() == 23
    monkeypatch.setenv("MAX_MODEL_CALLS_PER_DAY", "0")
    with pytest.raises(ValueError, match="positive integer"):
        quota.get_max_model_calls_per_day()


def test_daily_token_budget_has_default_and_is_read_at_call_time(monkeypatch):
    monkeypatch.delenv("DAILY_TOKEN_BUDGET", raising=False)
    assert quota.get_daily_token_budget() == 200000
    monkeypatch.setenv("DAILY_TOKEN_BUDGET", "50000")
    assert quota.get_daily_token_budget() == 50000
    monkeypatch.setenv("DAILY_TOKEN_BUDGET", "0")
    with pytest.raises(ValueError, match="positive integer"):
        quota.get_daily_token_budget()
