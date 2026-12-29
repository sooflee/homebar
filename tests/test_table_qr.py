"""Per-table QR URL contract, generation, and admin QR endpoint (issue #349)."""

from __future__ import annotations

import asyncio
import hashlib
import struct
import time
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, sign_session
from local_db import LocalDatabase
from table_qr import (
    QrEncodeError,
    qr_modules,
    qr_png,
    qr_svg,
    resolve_public_base_url,
    table_qr_url,
)

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
SECRET = "test-session-secret"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MATRIX_DIGESTS = {
    "https://app.example/t/demo-table-token": (
        29,
        "9827419f24e0171cb4f52bc976ae69119274618a4c192ca56f28060386386799",
    ),
    "https://orders.example/t/" + "Z" * 48: (
        37,
        "4c67763f77d792a2a1a96b510f87e0f4b3983afb04a7b270992735e521bb39d1",
    ),
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.delenv("HOMEBAR_LOCAL_DB", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)


def _signup(client: TestClient, **overrides: str) -> tuple[dict, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    client.cookies.clear()
    return response.json(), token


def _headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _create_table(
    client: TestClient, token: str, label: str = "Patio 4"
) -> dict:
    response = client.post(
        "/api/admin/tables", json={"label": label}, headers=_headers(token)
    )
    assert response.status_code == 201
    return response.json()["table"]


def _matrix_rows(text: str) -> list[str]:
    return [
        "".join("1" if value else "0" for value in row)
        for row in qr_modules(text)
    ]


def _parse_png(payload: bytes) -> tuple[tuple[int, int, int, int], bytes]:
    assert payload.startswith(PNG_SIGNATURE)
    offset = len(PNG_SIGNATURE)
    chunks: dict[bytes, bytes] = {}
    order: list[bytes] = []
    while offset < len(payload):
        (length,) = struct.unpack(">I", payload[offset : offset + 4])
        kind = payload[offset + 4 : offset + 8]
        data = payload[offset + 8 : offset + 8 + length]
        (crc,) = struct.unpack(
            ">I", payload[offset + 8 + length : offset + 12 + length]
        )
        assert crc == zlib.crc32(kind + data) & 0xFFFFFFFF
        order.append(kind)
        chunks[kind] = chunks.get(kind, b"") + data
        offset += 12 + length
    assert offset == len(payload)
    assert order == [b"IHDR", b"IDAT", b"IEND"]
    width, height, bit_depth, color_type, compression, filter_, interlace = (
        struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    )
    assert compression == 0
    assert filter_ == 0
    assert interlace == 0
    return (width, height, bit_depth, color_type), zlib.decompress(chunks[b"IDAT"])


def test_table_url_contract_uses_canonical_public_origin(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    assert (
        table_qr_url("https://app.example", "abc_123-XYZ")
        == "https://app.example/t/abc_123-XYZ"
    )
    # Only the URL path is encoded; reserved characters are percent-encoded.
    assert (
        table_qr_url("https://app.example", "a/b?c#d")
        == "https://app.example/t/a%2Fb%3Fc%23d"
    )

    _, token = _signup(client)
    table = _create_table(client, token)
    headers = _headers(token)

    default = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers)
    assert default.status_code == 200
    assert default.json()["url"] == f"http://testserver/t/{table['qr_token']}"

    monkeypatch.setenv("PUBLIC_BASE_URL", "  https://Orders.Example/  ")
    configured = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers)
    assert configured.status_code == 200
    assert configured.json()["url"] == (
        f"https://orders.example/t/{table['qr_token']}"
    )


def test_public_base_url_fails_closed_outside_local_dev(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _signup(client)
    table = _create_table(client, token)
    headers = {**_headers(token), "Host": "attacker.example"}
    monkeypatch.delenv("HOMEBAR_LOCAL_DB", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

    # Production/default without PUBLIC_BASE_URL never trusts the request Host header.
    missing = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers)
    assert missing.status_code == 500
    assert missing.json() == {"detail": "Public base URL is not configured"}
    assert "attacker.example" not in missing.text

    # Invalid PUBLIC_BASE_URL also fails closed instead of falling back to Host.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://attacker.example/path")
    invalid = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers)
    assert invalid.status_code == 500
    assert invalid.json() == {"detail": "Public base URL is not configured"}
    assert "attacker.example" not in invalid.text

    # A valid PUBLIC_BASE_URL wins regardless of the request Host.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://homebar-8d5.pages.dev")
    configured = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers)
    assert configured.status_code == 200
    assert configured.json()["url"] == (
        f"https://homebar-8d5.pages.dev/t/{table['qr_token']}"
    )


def test_public_base_url_worker_binding_and_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from starlette.requests import Request

    def fake_request(env: object | None = None) -> Request:
        scope: dict[str, object] = {
            "type": "http",
            "scheme": "http",
            "server": ("127.0.0.1", 8100),
            "headers": [(b"host", b"localhost:8100")],
        }
        if env is not None:
            scope["env"] = env
        return Request(scope)  # type: ignore[arg-type]

    monkeypatch.delenv("HOMEBAR_LOCAL_DB", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    with pytest.raises(ValueError):
        resolve_public_base_url(fake_request())

    binding = SimpleNamespace(PUBLIC_BASE_URL="  https://App.Example/  ")
    assert resolve_public_base_url(fake_request(binding)) == "https://app.example"

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example/unexpected-path")
    with pytest.raises(ValueError):
        resolve_public_base_url(fake_request())

    monkeypatch.delenv("PUBLIC_BASE_URL")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    assert resolve_public_base_url(fake_request()) == "http://localhost:8100"


def test_qr_matrix_matches_reference_vectors_and_is_deterministic() -> None:
    for text, (expected_size, expected_digest) in MATRIX_DIGESTS.items():
        rows = _matrix_rows(text)
        assert len(rows) == expected_size
        assert all(len(row) == expected_size for row in rows)
        digest = hashlib.sha256("\n".join(rows).encode()).hexdigest()
        assert digest == expected_digest
        assert _matrix_rows(text) == rows

    version_ten = _matrix_rows("https://e.co/t/" + "q" * 196)
    assert len(version_ten) == 57
    with pytest.raises(QrEncodeError):
        qr_modules("https://e.co/t/" + "q" * 200)


def test_svg_output_is_valid_deterministic_and_escaped() -> None:
    text = "https://app.example/t/demo-table-token"
    first = qr_svg(text, label='Patio "4" <script>')
    second = qr_svg(text, label='Patio "4" <script>')
    assert first == second
    total = len(qr_modules(text)) + 8
    assert first.startswith(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}"'
    )
    assert 'role="img"' in first
    assert 'aria-label="QR code for table Patio &quot;4&quot; &lt;script&gt;"' in first
    assert "<title>QR code for table Patio &quot;4&quot; &lt;script&gt;</title>" in first
    assert 'shape-rendering="crispEdges"' in first
    assert '<rect width="' in first and 'fill="#ffffff"' in first
    assert first.count("<path ") == 1
    assert "<script" not in first
    assert first.endswith("</svg>")


def test_png_output_is_a_valid_png_matching_the_qr_matrix() -> None:
    text = "https://app.example/t/demo-table-token"
    scale, border = 4, 4
    first = qr_png(text, scale=scale, border=border)
    assert first.startswith(PNG_SIGNATURE)
    assert qr_png(text, scale=scale, border=border) == first
    assert qr_png(text, scale=8).startswith(PNG_SIGNATURE)

    (width, height, bit_depth, color_type), raw = _parse_png(first)
    modules = qr_modules(text)
    size = len(modules) + border * 2
    assert bit_depth == 8
    assert color_type == 0
    assert width == height == size * scale
    assert len(raw) == height * (1 + width)
    for pixel_y in range(height):
        row_start = pixel_y * (1 + width)
        assert raw[row_start] == 0
        module_y = pixel_y // scale - border
        for pixel_x in range(width):
            module_x = pixel_x // scale - border
            dark = (
                0 <= module_y < len(modules)
                and 0 <= module_x < len(modules)
                and modules[module_y][module_x]
            )
            assert raw[row_start + 1 + pixel_x] == (0 if dark else 255)


def test_admin_qr_endpoint_requires_admin_and_is_bar_scoped(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    unauth = client.get("/api/admin/tables/table-1/qr")
    assert unauth.status_code == 401
    assert unauth.json() == {"detail": "Not authenticated"}

    _, token_a = _signup(client)
    now = int(time.time())
    staff_token = sign_session(
        {
            "bar_id": "bar-a",
            "role": "bartender",
            "shift_code_id": "code",
            "iat": now,
            "exp": now + 60,
        },
        SECRET,
    )
    table = _create_table(client, token_a, label="Patio 4")
    staff = client.get(
        f"/api/admin/tables/{table['id']}/qr", headers=_headers(staff_token)
    )
    assert staff.status_code == 401
    assert staff.json() == {"detail": "Not authenticated"}

    _, token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    headers_a, headers_b = _headers(token_a), _headers(token_b)
    other_table = _create_table(client, token_b, label="Patio 4")

    own = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers_a)
    assert own.status_code == 200
    body = own.json()
    assert set(body) == {"table", "url", "svg"}
    assert body["table"] == {"id": table["id"], "label": "Patio 4", "is_active": True}
    assert body["url"] == f"http://testserver/t/{table['qr_token']}"
    assert body["svg"] == qr_svg(body["url"], label="Patio 4")
    assert own.headers["cache-control"] == "no-store"
    assert "guest_token" not in own.text
    assert token_a not in own.text
    assert SIGNUP["password"] not in own.text

    foreign = client.get(f"/api/admin/tables/{table['id']}/qr", headers=headers_b)
    assert foreign.status_code == 404
    assert foreign.json() == {"detail": "Table not found"}
    missing = client.get("/api/admin/tables/missing/qr", headers=headers_a)
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Table not found"}
    other = client.get(
        f"/api/admin/tables/{other_table['id']}/qr", headers=headers_b
    )
    assert other.status_code == 200
    assert other.json()["table"]["id"] == other_table["id"]
    assert _count(db, "tables") == 2

    # The decoded URL path resolves to this exact table and bar.
    public = client.get(f"/api/bars/_tables/{table['qr_token']}")
    assert public.status_code == 200
    assert public.json()["bar"]["slug"] == "my-bar"
    assert public.json()["table"] == {"id": table["id"], "label": "Patio 4"}


def test_qr_image_formats_and_download_headers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    _, token = _signup(client)
    table = _create_table(client, token, label="Patio 4")
    headers = _headers(token)
    base = f"/api/admin/tables/{table['id']}/qr"
    url = f"http://testserver/t/{table['qr_token']}"

    svg = client.get(f"{base}?format=svg", headers=headers)
    assert svg.status_code == 200
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert svg.headers["content-disposition"] == 'inline; filename="table-Patio-4-qr.svg"'
    assert svg.headers["cache-control"] == "no-store"
    assert svg.text == qr_svg(url, label="Patio 4")

    svg_download = client.get(f"{base}?format=svg&download=1", headers=headers)
    assert svg_download.status_code == 200
    assert (
        svg_download.headers["content-disposition"]
        == 'attachment; filename="table-Patio-4-qr.svg"'
    )

    png = client.get(f"{base}?format=png", headers=headers)
    assert png.status_code == 200
    assert png.headers["content-type"] == "image/png"
    assert png.headers["content-disposition"] == 'inline; filename="table-Patio-4-qr.png"'
    assert png.content == qr_png(url)
    assert png.content.startswith(PNG_SIGNATURE)

    png_download = client.get(f"{base}?format=png&download=true", headers=headers)
    assert png_download.status_code == 200
    assert (
        png_download.headers["content-disposition"]
        == 'attachment; filename="table-Patio-4-qr.png"'
    )

    invalid = client.get(f"{base}?format=gif", headers=headers)
    assert invalid.status_code == 422


def test_inactive_missing_and_rotated_tokens_behave_safely(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    _, token = _signup(client)
    table = _create_table(client, token)
    headers = _headers(token)
    qr_url = f"/api/admin/tables/{table['id']}/qr"

    inactive = client.patch(
        f"/api/admin/tables/{table['id']}",
        json={"is_active": False},
        headers=headers,
    )
    assert inactive.status_code == 200
    assert client.get(qr_url, headers=headers).status_code == 409
    assert client.get(qr_url, headers=headers).json() == {
        "detail": "Table is inactive"
    }
    assert client.get(f"{qr_url}?format=svg", headers=headers).status_code == 409
    assert client.get(f"{qr_url}?format=png", headers=headers).status_code == 409
    public_inactive = client.get(f"/api/bars/_tables/{table['qr_token']}")
    assert public_inactive.status_code == 410
    assert public_inactive.json() == {"detail": "Table is unavailable"}

    assert (
        client.patch(
            f"/api/admin/tables/{table['id']}",
            json={"is_active": True},
            headers=headers,
        ).status_code
        == 200
    )
    assert client.get(qr_url, headers=headers).status_code == 200

    unknown = client.get("/api/bars/_tables/not-a-real-table-token")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Table not found"}

    # Straightforward token rotation simulation: the old token stops resolving and the
    # generated QR follows the current stored token.
    old_token = table["qr_token"]
    new_token = "rotated-table-token-value"
    asyncio.run(
        db.execute(
            "UPDATE tables SET qr_token = ? WHERE id = ?",
            (new_token, table["id"]),
        )
    )
    old_public = client.get(f"/api/bars/_tables/{old_token}")
    assert old_public.status_code == 404
    assert old_public.json() == {"detail": "Table not found"}
    new_public = client.get(f"/api/bars/_tables/{new_token}")
    assert new_public.status_code == 200
    assert new_public.json()["table"]["id"] == table["id"]

    rotated_qr = client.get(qr_url, headers=headers)
    assert rotated_qr.status_code == 200
    assert rotated_qr.json()["url"] == f"http://testserver/t/{new_token}"
    assert old_token not in rotated_qr.text


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]
