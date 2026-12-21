from __future__ import annotations

import pytest

from routes_admin import router as admin_router
from routes_auth import router as auth_router
from routes_public import router as public_router
from routes_staff import router as staff_router


@pytest.mark.parametrize(
    ("router", "prefix", "tag"),
    [
        (auth_router, "/api/auth", "auth"),
        (public_router, "/api/bars", "public"),
        (staff_router, "/api/staff", "staff"),
        (admin_router, "/api/admin", "admin"),
    ],
)
def test_domain_router_slots(router, prefix: str, tag: str) -> None:
    assert router.prefix == prefix
    assert router.tags == [tag]


def test_health_still_works_with_domain_routers(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
