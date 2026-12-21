from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": True}


def test_unknown_path_without_assets_is_404(client: TestClient) -> None:
    response = client.get("/b/some-bar")
    assert response.status_code == 404


def test_unknown_api_path_is_json_404(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
