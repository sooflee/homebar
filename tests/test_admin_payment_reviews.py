"""Admin payment-review queue API tests (issue #335, ADR 0025 slice 5b)."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, STAFF_SESSION_COOKIE, sign_session
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
NOW = "2026-12-28T12:00:00Z"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
REVIEW_KEYS = {
    "id",
    "order_id",
    "payment_session_id",
    "source",
    "reason",
    "detail",
    "provider_event_id",
    "resolution_status",
    "created_at",
    "resolved_at",
}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _signup(client: TestClient, **overrides) -> tuple[dict, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    client.cookies.clear()
    return response.json(), token


def _headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _insert_order_session(
    db: LocalDatabase,
    bar_id: str,
    order_id: str,
    session_id: str,
    *,
    guest_name: str = "Guest Name",
    guest_token: str = "guest-token-secret",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (order_id, bar_id, guest_token, guest_name, NOW, NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, created_at, updated_at) "
            "VALUES (?, ?, ?, 'stub', 1200, 'USD', 'open', ?, ?, ?)",
            (session_id, bar_id, order_id, f"claim-{session_id}", NOW, NOW),
        )
    )


def _insert_review(
    db: LocalDatabase,
    review_id: str,
    bar_id: str,
    *,
    order_id: str | None = None,
    payment_session_id: str | None = None,
    source: str = "webhook",
    reason: str = "metadata_mismatch",
    provider_event_id: str | None = None,
    detail: str = "",
    resolution_status: str = "open",
    created_at: str = NOW,
    resolved_at: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_review_events (id, bar_id, order_id, payment_session_id, "
            "source, reason, provider_event_id, detail, resolution_status, created_at, "
            "resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                review_id,
                bar_id,
                order_id,
                payment_session_id,
                source,
                reason,
                provider_event_id,
                detail,
                resolution_status,
                created_at,
                resolved_at,
            ),
        )
    )


def _list_reviews(client: TestClient, token: str, status: str | None = None):
    url = "/api/admin/payment-reviews"
    if status is not None:
        url += f"?status={status}"
    return client.get(url, headers=_headers(token))


def _patch_review(client: TestClient, token: str, review_id: str, body: dict):
    return client.patch(
        f"/api/admin/payment-reviews/{review_id}", json=body, headers=_headers(token)
    )


def test_payment_reviews_require_admin_session(client: TestClient, db: LocalDatabase) -> None:
    signup, token = _signup(client)
    user, bar = signup["user"], signup["bar"]
    now = int(time.time())
    _insert_review(db, "review-1", bar["id"], detail="needs a look")

    for headers in (
        {},
        _headers(token[:-1] + ("A" if token[-1] != "A" else "B")),
        _headers(
            sign_session(
                {
                    "bar_id": bar["id"],
                    "role": "bartender",
                    "shift_code_id": "code-1",
                    "iat": now,
                    "exp": now + 60,
                },
                SECRET,
            )
        ),
    ):
        listing = client.get("/api/admin/payment-reviews", headers=headers)
        patching = client.patch(
            "/api/admin/payment-reviews/review-1",
            json={"resolution_status": "resolved"},
            headers=headers,
        )
        for response in (listing, patching):
            assert response.status_code == 401
            assert response.json() == {"detail": "Not authenticated"}

    staff_cookie = sign_session(
        {
            "bar_id": bar["id"],
            "role": "server",
            "shift_code_id": "code-2",
            "iat": now,
            "exp": now + 60,
        },
        SECRET,
    )
    staff_headers = {"Cookie": f"{STAFF_SESSION_COOKIE}={staff_cookie}"}
    assert client.get("/api/admin/payment-reviews", headers=staff_headers).status_code == 401
    assert (
        client.patch(
            "/api/admin/payment-reviews/review-1",
            json={"resolution_status": "ignored"},
            headers=staff_headers,
        ).status_code
        == 401
    )
    # A deleted admin user session is also rejected, and the row is untouched.
    asyncio.run(db.execute("DELETE FROM users WHERE id = ?", (user["id"],)))
    assert _list_reviews(client, token).status_code == 401
    deleted_patch = _patch_review(
        client, token, "review-1", {"resolution_status": "resolved"}
    )
    assert deleted_patch.status_code == 401
    row = asyncio.run(
        db.fetch_one(
            "SELECT resolution_status FROM payment_review_events WHERE id = ?", ("review-1",)
        )
    )
    assert row == {"resolution_status": "open"}


def test_payment_reviews_list_filters_and_response_shape(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    _insert_order_session(db, bar_id, "order-1", "session-1")
    _insert_review(
        db,
        "review-open",
        bar_id,
        order_id="order-1",
        payment_session_id="session-1",
        source="webhook",
        reason="metadata_mismatch",
        provider_event_id="evt-1",
        detail="bounded detail",
        created_at="2026-12-28T12:00:00Z",
    )
    _insert_review(
        db,
        "review-resolved",
        bar_id,
        source="reconcile",
        reason="provider_ambiguity",
        resolution_status="resolved",
        created_at="2026-12-28T12:01:00Z",
        resolved_at="2026-12-28T12:02:00Z",
    )
    _insert_review(
        db,
        "review-ignored",
        bar_id,
        source="expire",
        reason="expire_failure",
        resolution_status="ignored",
        created_at="2026-12-28T12:03:00Z",
        resolved_at="2026-12-28T12:04:00Z",
    )

    everything = _list_reviews(client, token)
    assert everything.status_code == 200
    reviews = everything.json()["payment_reviews"]
    assert [review["id"] for review in reviews] == [
        "review-ignored",
        "review-resolved",
        "review-open",
    ]
    assert set(reviews[0]) == REVIEW_KEYS
    open_row = next(review for review in reviews if review["id"] == "review-open")
    assert open_row == {
        "id": "review-open",
        "order_id": "order-1",
        "payment_session_id": "session-1",
        "source": "webhook",
        "reason": "metadata_mismatch",
        "detail": "bounded detail",
        "provider_event_id": "evt-1",
        "resolution_status": "open",
        "created_at": "2026-12-28T12:00:00Z",
        "resolved_at": None,
    }
    assert "Guest Name" not in everything.text
    assert "guest-token-secret" not in everything.text
    assert "bar_id" not in open_row

    for status, expected_id in (
        ("open", "review-open"),
        ("resolved", "review-resolved"),
        ("ignored", "review-ignored"),
    ):
        filtered = _list_reviews(client, token, status)
        assert filtered.status_code == 200
        assert [review["id"] for review in filtered.json()["payment_reviews"]] == [expected_id]
    assert _list_reviews(client, token, "bogus").status_code == 422


def test_payment_reviews_list_and_patch_are_bar_scoped(
    client: TestClient, db: LocalDatabase
) -> None:
    signup_a, token_a = _signup(client)
    signup_b, token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    _insert_review(db, "review-a", signup_a["bar"]["id"], detail="a")
    _insert_review(db, "review-b", signup_b["bar"]["id"], detail="b")

    list_a = _list_reviews(client, token_a)
    list_b = _list_reviews(client, token_b)
    assert [review["id"] for review in list_a.json()["payment_reviews"]] == ["review-a"]
    assert [review["id"] for review in list_b.json()["payment_reviews"]] == ["review-b"]

    cross = _patch_review(client, token_a, "review-b", {"resolution_status": "resolved"})
    assert cross.status_code == 404
    assert cross.json() == {"detail": "Payment review not found"}
    untouched = asyncio.run(
        db.fetch_one(
            "SELECT resolution_status, resolved_at FROM payment_review_events WHERE id = ?",
            ("review-b",),
        )
    )
    assert untouched == {"resolution_status": "open", "resolved_at": None}

    missing = _patch_review(client, token_a, "does-not-exist", {"resolution_status": "ignored"})
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Payment review not found"}


def test_payment_review_resolve_and_ignore_are_idempotent(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    _insert_review(db, "review-resolve", bar_id)
    _insert_review(
        db, "review-ignore", bar_id, source="expire", reason="expire_failure"
    )

    resolved = _patch_review(client, token, "review-resolve", {"resolution_status": "resolved"})
    assert resolved.status_code == 200
    resolved_body = resolved.json()
    assert set(resolved_body) == REVIEW_KEYS
    assert resolved_body["resolution_status"] == "resolved"
    assert resolved_body["resolved_at"] is not None
    assert resolved_body["resolved_at"].endswith("Z")
    first_resolved_at = resolved_body["resolved_at"]

    repeat = _patch_review(client, token, "review-resolve", {"resolution_status": "resolved"})
    assert repeat.status_code == 200
    assert repeat.json() == resolved_body
    assert repeat.json()["resolved_at"] == first_resolved_at

    corrected = _patch_review(client, token, "review-resolve", {"resolution_status": "ignored"})
    assert corrected.status_code == 200
    assert corrected.json()["resolution_status"] == "ignored"
    assert corrected.json()["resolved_at"] == first_resolved_at

    ignored = _patch_review(client, token, "review-ignore", {"resolution_status": "ignored"})
    assert ignored.status_code == 200
    assert ignored.json()["resolution_status"] == "ignored"
    assert ignored.json()["resolved_at"].endswith("Z")

    stored = asyncio.run(
        db.fetch_one(
            "SELECT resolution_status, resolved_at FROM payment_review_events WHERE id = ?",
            ("review-resolve",),
        )
    )
    assert stored == {"resolution_status": "ignored", "resolved_at": first_resolved_at}


@pytest.mark.parametrize(
    "body",
    [
        {"resolution_status": "open"},
        {"resolution_status": "RESOLVED"},
        {"resolution_status": ""},
        {"resolution_status": None},
        {"resolution_status": 1},
        {"resolution_status": ["resolved"]},
        {},
    ],
)
def test_patch_payment_review_validates_resolution_status(
    client: TestClient, db: LocalDatabase, body: dict
) -> None:
    signup, token = _signup(client)
    _insert_review(db, "review-1", signup["bar"]["id"])
    response = _patch_review(client, token, "review-1", body)
    assert response.status_code == 422
    assert response.json() == {"detail": "resolution_status must be resolved or ignored"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT resolution_status, resolved_at FROM payment_review_events WHERE id = ?",
            ("review-1",),
        )
    )
    assert row == {"resolution_status": "open", "resolved_at": None}


def test_payment_review_detail_is_bounded_in_responses(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    _insert_review(db, "review-long", signup["bar"]["id"], detail="x" * 800)
    response = _list_reviews(client, token)
    assert response.status_code == 200
    detail = response.json()["payment_reviews"][0]["detail"]
    assert detail == "x" * 500
    assert len(detail) == 500


def test_resolved_review_is_not_reopened_or_duplicated_on_replay(
    client: TestClient, db: LocalDatabase
) -> None:
    from payments import record_payment_review_event

    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    _insert_order_session(db, bar_id, "order-1", "session-1")
    _insert_order_session(db, bar_id, "order-2", "session-2")

    async def record(**overrides):
        values = {
            "source": "webhook",
            "reason": "late_settlement",
            "order_id": "order-1",
            "payment_session_id": "session-1",
            "provider_event_id": "evt-replay",
            "detail": "late paid event",
            "now": NOW,
        }
        values.update(overrides)
        return await record_payment_review_event(db, bar_id, **values)

    assert asyncio.run(record()) is True
    reviews = _list_reviews(client, token).json()["payment_reviews"]
    assert len(reviews) == 1
    review_id = reviews[0]["id"]

    resolved = _patch_review(client, token, review_id, {"resolution_status": "resolved"})
    assert resolved.status_code == 200
    resolved_at = resolved.json()["resolved_at"]

    # Provider-event replay after resolution is deduped and never reopens the row.
    assert asyncio.run(record(detail="replayed detail")) is False
    stored = asyncio.run(
        db.fetch_all(
            "SELECT id, resolution_status, resolved_at, detail FROM payment_review_events "
            "WHERE bar_id = ?",
            (bar_id,),
        )
    )
    assert stored == [
        {
            "id": review_id,
            "resolution_status": "resolved",
            "resolved_at": resolved_at,
            "detail": "late paid event",
        }
    ]
    assert _list_reviews(client, token, "open").json()["payment_reviews"] == []

    # Internal (provider_event_id NULL) reconcile mirror is deduped the same way.
    assert (
        asyncio.run(
            record(
                source="reconcile",
                reason="provider_ambiguity",
                provider_event_id=None,
                detail="provider ambiguous",
            )
        )
        is True
    )
    internal = next(
        review
        for review in _list_reviews(client, token, "open").json()["payment_reviews"]
        if review["source"] == "reconcile"
    )
    assert (
        _patch_review(client, token, internal["id"], {"resolution_status": "ignored"}).status_code
        == 200
    )
    assert (
        asyncio.run(
            record(
                source="reconcile",
                reason="provider_ambiguity",
                provider_event_id=None,
                detail="retry",
            )
        )
        is False
    )

    # A distinct order with the same source/reason gets its own open row.
    assert (
        asyncio.run(
            record(
                source="reconcile",
                reason="provider_ambiguity",
                provider_event_id=None,
                order_id="order-2",
                payment_session_id="session-2",
                detail="other order",
            )
        )
        is True
    )
    open_reviews = _list_reviews(client, token, "open").json()["payment_reviews"]
    assert [(review["order_id"], review["resolution_status"]) for review in open_reviews] == [
        ("order-2", "open")
    ]
    assert len(_list_reviews(client, token).json()["payment_reviews"]) == 3


def test_record_payment_review_event_bounds_detail(db: LocalDatabase) -> None:
    from payments import PAYMENT_REVIEW_DETAIL_MAX, record_payment_review_event

    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, created_at, updated_at) "
            "VALUES ('bar-1', 'bar-1', 'Bar', ?, ?)",
            (NOW, NOW),
        )
    )
    _insert_order_session(db, "bar-1", "order-1", "session-1")
    inserted = asyncio.run(
        record_payment_review_event(
            db,
            "bar-1",
            source="expire",
            reason="expire_failure",
            order_id="order-1",
            payment_session_id="session-1",
            detail="d" * (PAYMENT_REVIEW_DETAIL_MAX + 50),
            now=NOW,
        )
    )
    assert inserted is True
    row = asyncio.run(
        db.fetch_one(
            "SELECT detail, created_at, resolution_status, resolved_at "
            "FROM payment_review_events"
        )
    )
    assert row == {
        "detail": "d" * PAYMENT_REVIEW_DETAIL_MAX,
        "created_at": NOW,
        "resolution_status": "open",
        "resolved_at": None,
    }


def test_payment_review_routes_work_in_new_app_without_secret(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app) as client:
        signup, token = _signup(client)
        _insert_review(db, "review-1", signup["bar"]["id"])
        assert _list_reviews(client, token).status_code == 200
        monkeypatch.delenv("SESSION_SECRET")
        response = _list_reviews(client, token)
        assert response.status_code == 500
        assert response.json() == {"detail": "SESSION_SECRET is not configured"}
