"""Public/auth JSON body size + nesting guards (#169)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_oversized_json_body_is_rejected_413(client: TestClient) -> None:
    body = '{"error_name":"x","error_message":"' + ("a" * (70 * 1024)) + '"}'
    response = client.post(
        "/api/bars/client-errors",
        content=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Request body too large"


def test_deeply_nested_json_is_rejected_400_not_500(client: TestClient) -> None:
    nested = ("[" * 2000) + ("]" * 2000)
    for path in ("/api/bars/client-errors", "/api/auth/login"):
        response = client.post(
            path,
            content=nested.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 400, path
        assert response.status_code < 500
