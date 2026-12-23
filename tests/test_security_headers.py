from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from main import create_app
from security_headers import SECURITY_HEADERS

ROOT = Path(__file__).resolve().parents[1]
PAGES_HEADERS = ROOT / "frontend" / "public" / "_headers"


def _assert_security_headers(headers: dict[str, str]) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert headers.get(name) == value
    csp = headers["Content-Security-Policy"]
    for token in (
        "frame-ancestors 'none'",
        "script-src 'self'",
        "object-src 'none'",
        "default-src 'self'",
    ):
        assert token in csp
    assert "unsafe-inline" not in csp


def test_security_headers_on_api_response(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    _assert_security_headers(response.headers)


def test_security_headers_on_404_responses(client: TestClient) -> None:
    missing_api = client.get("/api/does-not-exist")
    assert missing_api.status_code == 404
    assert missing_api.json() == {"detail": "Not Found"}
    _assert_security_headers(missing_api.headers)

    missing_page = client.get("/some-missing-page")
    assert missing_page.status_code == 404
    _assert_security_headers(missing_page.headers)


def test_docs_and_openapi_disabled_in_production(monkeypatch) -> None:
    monkeypatch.delenv("HOMEBAR_LOCAL_DB", raising=False)
    app = create_app()
    with TestClient(app) as test_client:
        for path in ("/api/docs", "/api/openapi.json"):
            response = test_client.get(path)
            assert response.status_code == 404
            assert response.json() == {"detail": "Not Found"}
            _assert_security_headers(response.headers)


def test_docs_enabled_with_local_db_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", str(tmp_path / "local.db"))
    app = create_app()
    with TestClient(app) as test_client:
        docs = test_client.get("/api/docs")
        assert docs.status_code == 200
        assert "text/html" in docs.headers["content-type"]
        assert "Content-Security-Policy" not in docs.headers
        for name, value in SECURITY_HEADERS.items():
            if name != "Content-Security-Policy":
                assert docs.headers.get(name) == value

        schema = test_client.get("/api/openapi.json")
        assert schema.status_code == 200
        assert schema.json()["info"]["title"] == "Homebar API"
        _assert_security_headers(schema.headers)


def test_pages_headers_file_matches_python_constants() -> None:
    assert PAGES_HEADERS.is_file()
    headers: dict[str, str] = {}
    block: str | None = None
    for raw in PAGES_HEADERS.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        if not raw.startswith((" ", "\t")):
            block = raw.strip()
            continue
        if block == "/*":
            name, value = raw.strip().split(":", 1)
            headers[name.strip()] = value.strip()
    assert headers == SECURITY_HEADERS
