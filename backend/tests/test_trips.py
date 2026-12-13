from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import auth
from backend.app.db import connect
from backend.app.main import app
from backend.app.trips import max_saved_trips_per_user_demo

DEMO_TRIP_LIMIT_MESSAGE = "Sample plan limit reached. Delete a saved sample plan to add another."


REQUEST = {
    "destination": "Jaipur",
    "days": 1,
    "budget": 5000,
    "interests": ["history"],
    "style": "relaxed",
    "start_date": None,
    "avoid": [],
}
DRAFT = {
    "city": "Jaipur",
    "days": [
        {
            "day": 1,
            "date": None,
            "weather_note": None,
            "stops": [
                {
                    "name": "Amber Fort",
                    "area": "Amer",
                    "time_slot": "morning",
                    "duration_minutes": 90,
                    "est_cost_inr": 500,
                    "notes": "Check current details.",
                    "passage_ids": [],
                    "sources": [],
                    "unverified": True,
                }
            ],
        }
    ],
    "total_est_cost_inr": 500,
    "assumptions": [],
}


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "trips.db"))
    auth._failed_attempts.clear()
    return TestClient(app)


def _token(client, email):
    response = client.post("/auth/register", json={"email": email, "password": "correct horse"})
    return response.json()["token"]


def _body(**overrides):
    result = {"draft": DRAFT, "checks": [], "cost_breakdown": {"estimate_inr": 500}, "demo": False}
    result.update(overrides.pop("result", {}))
    body = {"request": REQUEST, "result": result}
    body.update(overrides)
    return body


def test_save_approve_list_and_delete_trip(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    saved = client.post("/trips", json=_body(), headers=headers)
    assert saved.status_code == 201
    trip = saved.json()
    assert trip["title"] == "Jaipur · 1 days"
    assert trip["status"] == "draft"

    approved = client.post(f"/trips/{trip['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_at"]
    assert client.get("/trips?status=approved", headers=headers).json()["trips"][0]["id"] == trip["id"]
    assert client.get(f"/trips/{trip['id']}", headers=headers).json()["draft"]["city"] == "Jaipur"
    assert client.delete(f"/trips/{trip['id']}", headers=headers).status_code == 204
    assert client.get(f"/trips/{trip['id']}", headers=headers).status_code == 404


def test_saved_trip_keeps_the_step_trace(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    trace = [
        {"name": "draft", "kind": "model", "outcome": "1 days drafted with gemini", "seconds": 1.5, "calls": 1},
        {"name": "hard checks", "kind": "code", "outcome": "3 of 3 checks passed", "seconds": 0.01, "calls": 0},
    ]
    saved = client.post("/trips", json=_body(result={"trace": trace}), headers=headers)
    assert saved.status_code == 201
    assert saved.json()["trace"] == trace
    assert client.get(f"/trips/{saved.json()['id']}", headers=headers).json()["trace"] == trace
    assert client.get("/trips", headers=headers).json()["trips"][0]["trace"] == trace


def test_saved_trip_trace_keeps_only_the_safe_fields(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    trace = [
        {"name": "draft", "kind": "model", "outcome": "ok", "seconds": 1, "calls": 1,
         "prompt": "secret prompt", "api_key": "sk-123", "note": "typed by the user"},
        {"name": "step", "kind": "mystery", "outcome": "unknown kinds fall back", "seconds": -4, "calls": "2"},
    ]
    saved = client.post("/trips", json=_body(result={"trace": trace}), headers=headers)
    assert saved.status_code == 201
    assert saved.json()["trace"] == [
        {"name": "draft", "kind": "model", "outcome": "ok", "seconds": 1.0, "calls": 1},
        {"name": "step", "kind": "code", "outcome": "unknown kinds fall back", "seconds": 0.0, "calls": 2},
    ]


def test_saved_trip_without_a_trace_stores_an_empty_list(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    saved = client.post("/trips", json=_body(), headers=headers)
    assert saved.status_code == 201
    assert saved.json()["trace"] == []


def test_demo_mode_saves_and_approves_sample_trips(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}

    saved = client.post("/trips", json=_body(result={"demo": True}), headers=headers)
    assert saved.status_code == 201
    trip = saved.json()
    assert trip["demo"] is True

    approved = client.post(f"/trips/{trip['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["demo"] is True

    listed = client.get("/trips", headers=headers).json()["trips"]
    assert listed[0]["demo"] is True
    detail = client.get(f"/trips/{trip['id']}", headers=headers).json()
    assert detail["demo"] is True


def test_demo_trips_still_require_a_signed_in_user(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    client = _client(tmp_path, monkeypatch)
    assert client.post("/trips", json=_body(result={"demo": True})).status_code == 401
    assert client.post("/trips/1/approve").status_code == 401


def test_plan_demo_flag_must_match_the_server_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}

    live_plan = client.post("/trips", json=_body(), headers=headers)
    assert live_plan.status_code == 422
    assert "sample plan" in live_plan.json()["detail"].lower()

    monkeypatch.setenv("DEMO_MODE", "0")
    sample_plan = client.post("/trips", json=_body(result={"demo": True}), headers=headers)
    assert sample_plan.status_code == 422
    assert "public preview" in sample_plan.json()["detail"].lower()


def test_server_decides_the_demo_flag_without_a_separate_client_field(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}

    sample_body = _body(result={"demo": True})
    sample_body["demo"] = False
    sample = client.post("/trips", json=sample_body, headers=headers)
    assert sample.status_code == 201
    assert sample.json()["demo"] is True

    monkeypatch.setenv("DEMO_MODE", "0")
    live_body = _body()
    live_body["demo"] = True
    live = client.post("/trips", json=live_body, headers=headers)
    assert live.status_code == 201
    assert live.json()["demo"] is False


def test_demo_trip_limit_is_read_at_call_time_and_has_a_friendly_message(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("MAX_SAVED_TRIPS_PER_USER_DEMO", "1")
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}

    assert client.post("/trips", json=_body(result={"demo": True}), headers=headers).status_code == 201
    limited = client.post("/trips", json=_body(result={"demo": True}), headers=headers)
    assert limited.status_code == 409
    assert limited.json()["detail"] == DEMO_TRIP_LIMIT_MESSAGE

    monkeypatch.setenv("MAX_SAVED_TRIPS_PER_USER_DEMO", "2")
    assert client.post("/trips", json=_body(result={"demo": True}), headers=headers).status_code == 201


@pytest.mark.parametrize("value", ["0", "101", "not-a-number"])
def test_demo_trip_limit_setting_is_validated(monkeypatch, value):
    monkeypatch.setenv("MAX_SAVED_TRIPS_PER_USER_DEMO", value)
    with pytest.raises(ValueError):
        max_saved_trips_per_user_demo()


def test_demo_trip_limit_defaults_to_ten(monkeypatch):
    monkeypatch.delenv("MAX_SAVED_TRIPS_PER_USER_DEMO", raising=False)
    assert max_saved_trips_per_user_demo() == 10


def test_trips_are_private_to_the_owner(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    first = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    second = {"Authorization": f"Bearer {_token(client, 'two@example.com')}"}
    trip_id = client.post("/trips", json=_body(), headers=first).json()["id"]
    assert client.get(f"/trips/{trip_id}", headers=second).status_code == 404
    assert client.post(f"/trips/{trip_id}/approve", headers=second).status_code == 404
    assert client.delete(f"/trips/{trip_id}", headers=second).status_code == 404


def test_trip_validation_size_and_count_limits(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client, 'one@example.com')}"}
    invalid = _body(result={"draft": {"city": "Jaipur"}})
    assert client.post("/trips", json=invalid, headers=headers).status_code == 422
    oversized = _body(title="x" * (200 * 1024))
    assert client.post("/trips", json=oversized, headers=headers).status_code == 413

    with connect() as connection:
        for index in range(50):
            connection.execute(
                """
                INSERT INTO trips(
                    user_id, title, request_json, draft_json, checks_json, cost_json,
                    demo, status, created_at
                ) VALUES (1, ?, ?, ?, ?, ?, 1, 'draft', ?)
                """,
                ("Trip", "{}", "{}", "[]", "{}", datetime.now(timezone.utc).isoformat()),
            )
        connection.commit()
    assert client.post("/trips", json=_body(), headers=headers).status_code == 409


def test_trip_endpoints_require_authentication(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.post("/trips", json=_body()).status_code == 401
    assert client.get("/trips").status_code == 401
    assert client.get("/trips/1").status_code == 401
    assert client.post("/trips/1/approve").status_code == 401
    assert client.delete("/trips/1").status_code == 401
