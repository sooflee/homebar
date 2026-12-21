from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase
from main import create_app

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


@pytest.fixture
def db() -> Iterator[LocalDatabase]:
    database = LocalDatabase(":memory:", MIGRATIONS_DIR)
    try:
        yield database
    finally:
        database.close()


@pytest.fixture
def client(db: LocalDatabase) -> Iterator[TestClient]:
    app = create_app()
    app.state.db = db
    with TestClient(app) as test_client:
        yield test_client
