import importlib
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

import backend.app.main as main_module


def _client_with_origins(monkeypatch, origins=None):
    if origins is None:
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ORIGINS", origins)
    refreshed = importlib.reload(main_module)
    return TestClient(refreshed.app)


def _preflight(client, origin):
    return client.options(
        "/plan",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_options_returns_form_values():
    response = TestClient(main_module.app).get("/options")
    assert response.status_code == 200
    data = response.json()
    assert data["cities"] == ["Jaipur", "Chennai", "Goa"]
    assert data["destinations"] == [
        {"name": "Jaipur", "lat": 26.9124, "lon": 75.7873},
        {"name": "Chennai", "lat": 13.0827, "lon": 80.2707},
        {"name": "Goa", "lat": 15.4909, "lon": 73.8278},
    ]
    assert data["styles"] == ["relaxed", "packed"]
    assert data["day_range"] == {"min": 1, "max": 7}
    today = datetime.now(timezone.utc).date()
    assert data["forecast_window"] == {
        "start": today.isoformat(),
        "end": (today + timedelta(days=15)).isoformat(),
    }
    assert "history" in data["interest_suggestions"]
    assert "demo_mode" in data
    assert "mode_source" in data
    assert "ask_guide_enabled" in data
    assert "login_required" in data
    assert data["trips_can_be_saved"] is True


def _clear_model_keys(monkeypatch):
    for name in ("LLM_API_KEY", "SECONDARY_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_options_reports_demo_mode_and_login_requirement(monkeypatch):
    client = TestClient(main_module.app)
    cases = [
        (None, None, True, "auto: no model keys"),
        (None, "primary", False, "auto: model keys"),
        (None, "secondary", False, "auto: model keys"),
        (None, "both", False, "auto: model keys"),
        ("1", None, True, "env"),
        ("true", "primary", True, "env"),
        ("0", None, False, "env"),
        ("false", "secondary", False, "env"),
    ]
    for demo_value, key, expected_demo, expected_source in cases:
        if demo_value is None:
            monkeypatch.delenv("DEMO_MODE", raising=False)
        else:
            monkeypatch.setenv("DEMO_MODE", demo_value)
        _clear_model_keys(monkeypatch)
        if key in {"primary", "both"}:
            monkeypatch.setenv("LLM_API_KEY", "test-primary-key")
        if key in {"secondary", "both"}:
            monkeypatch.setenv("SECONDARY_LLM_API_KEY", "test-secondary-key")
        data = client.get("/options").json()
        assert data["demo_mode"] is expected_demo
        assert data["mode_source"] == expected_source
        assert data["login_required"] is not expected_demo


def test_options_reports_ask_guide_enabled(monkeypatch):
    client = TestClient(main_module.app)
    for value, expected in ((None, True), ("1", True), ("true", True), ("0", False), ("false", False)):
        if value is None:
            monkeypatch.delenv("ASK_GUIDE_ENABLED", raising=False)
        else:
            monkeypatch.setenv("ASK_GUIDE_ENABLED", value)
        assert client.get("/options").json()["ask_guide_enabled"] is expected


def test_cors_defaults_allow_both_local_frontend_origins(monkeypatch):
    client = _client_with_origins(monkeypatch)
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        response = _preflight(client, origin)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_cors_preflight_allows_the_authorization_header(monkeypatch):
    client = _client_with_origins(monkeypatch)
    response = client.options(
        "/plan",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert response.status_code == 200
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in allowed
    assert "content-type" in allowed


def test_cors_environment_value_replaces_defaults(monkeypatch):
    client = _client_with_origins(monkeypatch, "https://frontend.example, https://preview.example")
    allowed = _preflight(client, "https://frontend.example")
    blocked = _preflight(client, "http://localhost:5173")
    assert allowed.headers["access-control-allow-origin"] == "https://frontend.example"
    assert "access-control-allow-origin" not in blocked.headers
