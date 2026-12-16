from fastapi.testclient import TestClient

import backend.app.main as main_module


client = TestClient(main_module.app)


def _build_dist(tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><body><div id="root">Cairn</div></body></html>',
        encoding="utf-8",
    )
    (assets / "app.js").write_text("window.cairn = true;", encoding="utf-8")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", tmp_path)


def test_root_and_unknown_client_route_serve_the_frontend(tmp_path, monkeypatch):
    _build_dist(tmp_path, monkeypatch)

    root = client.get("/")
    unknown = client.get("/my-trips/42")

    assert root.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert "Cairn" in root.text
    assert unknown.status_code == 200
    assert unknown.text == root.text
    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert asset.text == "window.cairn = true;"


def test_api_paths_are_not_handled_by_the_frontend_fallback(tmp_path, monkeypatch):
    _build_dist(tmp_path, monkeypatch)

    health = client.get("/health")
    unknown_api = client.get("/trips/not-a-number")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert unknown_api.status_code == 401
    assert "<!doctype html>" not in unknown_api.text.lower()


def test_security_headers_are_added_to_frontend_and_api_responses(tmp_path, monkeypatch):
    _build_dist(tmp_path, monkeypatch)
    for response in (client.get("/"), client.get("/health")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert response.headers["x-frame-options"] == "DENY"
        csp = response.headers["content-security-policy"]
        directives = {
            part.strip().split()[0]: part.strip().split()[1:]
            for part in csp.split(";")
            if part.strip()
        }
        assert "default-src 'self'" in csp
        assert directives["img-src"] == [
            "'self'",
            "data:",
            "https://tile.openstreetmap.org",
            "https://*.tile.openstreetmap.org",
        ]
        assert "*" not in directives["img-src"]
        assert "style-src 'self' 'unsafe-inline'" in csp
