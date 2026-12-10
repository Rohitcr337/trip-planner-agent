from fastapi.testclient import TestClient

from backend.app.http_guard import (
    MAX_BODY_BYTES,
    SlidingWindowRateLimiter,
    client_address,
    reset_rate_limiter,
)
from backend.app.main import app

client = TestClient(app)


def test_sliding_window_allows_limit_then_reports_retry_delay():
    now = [1_000.0]
    limiter = SlidingWindowRateLimiter(window_seconds=60, clock=lambda: now[0])

    assert limiter.check("client", 2) == (True, 0)
    assert limiter.check("client", 2) == (True, 0)
    allowed, retry_after = limiter.check("client", 2)

    assert allowed is False
    assert retry_after == 60

    now[0] += 61
    assert limiter.check("client", 2) == (True, 0)


def test_rate_limiter_evicts_old_clients_instead_of_growing_without_bound():
    limiter = SlidingWindowRateLimiter(window_seconds=60, max_clients=2, clock=lambda: 1_000.0)

    assert limiter.check("one", 5) == (True, 0)
    assert limiter.check("two", 5) == (True, 0)
    assert limiter.check("three", 5) == (True, 0)
    assert limiter.size() == 2

    # The least-recently-used client was evicted, so it may be tracked again.
    assert limiter.check("one", 5) == (True, 0)
    assert limiter.size() == 2


def test_proxy_address_uses_first_forwarded_entry_only_when_trusted(monkeypatch):
    scope = {
        "client": ("203.0.113.10", 443),
        "headers": [(b"x-forwarded-for", b"198.51.100.7, 10.0.0.1")],
    }

    monkeypatch.delenv("TRUST_PROXY", raising=False)
    assert client_address(scope) == "203.0.113.10"

    monkeypatch.setenv("TRUST_PROXY", "0")
    assert client_address(scope) == "203.0.113.10"

    monkeypatch.setenv("TRUST_PROXY", "1")
    assert client_address(scope) == "198.51.100.7"


def test_register_rate_limit_is_read_at_call_time_and_returns_retry_hint(monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("RATE_LIMIT_REGISTER_PER_HOUR", "1")
    body = {"email": "not-an-email", "password": "short"}

    first = client.post("/auth/register", json=body)
    second = client.post("/auth/register", json=body)

    assert first.status_code == 422
    assert second.status_code == 429
    detail = second.json()["detail"]
    assert "Too many requests" in detail
    assert "try again" in detail
    assert second.headers["retry-after"]

    monkeypatch.setenv("RATE_LIMIT_REGISTER_PER_HOUR", "2")
    third = client.post("/auth/register", json=body)
    assert third.status_code == 422


def test_plan_rate_limit_returns_429_before_planning(monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("RATE_LIMIT_PLAN_PER_HOUR", "1")

    first = client.post("/plan", json={})
    second = client.post("/plan", json={})

    assert first.status_code == 422
    assert second.status_code == 429
    assert "try again" in second.json()["detail"].lower()


def test_trusted_proxy_clients_get_separate_login_buckets(monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("TRUST_PROXY", "1")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_HOUR", "1")
    body = {"email": "missing@example.com", "password": "wrong password"}

    first = client.post("/auth/login", json=body, headers={"X-Forwarded-For": "198.51.100.7, 10.0.0.1"})
    other_client = client.post("/auth/login", json=body, headers={"X-Forwarded-For": "203.0.113.20"})
    blocked = client.post("/auth/login", json=body, headers={"X-Forwarded-For": "198.51.100.7"})

    assert first.status_code == 401
    assert other_client.status_code == 401
    assert blocked.status_code == 429


def test_untrusted_proxy_header_does_not_split_the_client_bucket(monkeypatch):
    reset_rate_limiter()
    monkeypatch.setenv("TRUST_PROXY", "0")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_HOUR", "1")
    body = {"email": "missing@example.com", "password": "wrong password"}

    first = client.post("/auth/login", json=body, headers={"X-Forwarded-For": "198.51.100.7"})
    second = client.post("/auth/login", json=body, headers={"X-Forwarded-For": "203.0.113.20"})

    assert first.status_code == 401
    assert second.status_code == 429


def test_request_body_over_256_kb_is_rejected_before_validation():
    reset_rate_limiter()
    response = client.post(
        "/parse-trip",
        content=b"x" * (MAX_BODY_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert "256 KB" in response.json()["detail"]
