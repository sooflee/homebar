from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] is True
    assert isinstance(payload["release"], str) and payload["release"]


def test_health_reports_release_from_env(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RELEASE", "abc1234")
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["release"] == "abc1234"


def test_release_normalizes_full_git_sha() -> None:
    from release import normalize_release

    assert normalize_release("a" * 40) == "aaaaaaa"
    assert normalize_release("  abc1234  ") == "abc1234"
    assert normalize_release("x" * 50) == "x" * 40
    assert normalize_release(None) == ""


def test_unknown_path_without_assets_is_404(client: TestClient) -> None:
    response = client.get("/b/some-bar")
    assert response.status_code == 404


def test_unknown_api_path_is_json_404(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
