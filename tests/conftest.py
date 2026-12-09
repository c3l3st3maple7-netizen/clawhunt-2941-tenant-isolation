"""Test harness: fresh schema, owner-run migrations, app-role connections.

The database owner (``ADMIN_DATABASE_URL``) creates the schema, runs the migrations
(it also creates the unprivileged app role) and seeds fixtures. Everything the tests
exercise runs over ``DATABASE_URL`` — the app role, subject to RLS.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

os.environ.setdefault("TENANT_JWT_SECRET", "local-test-secret")
os.environ.setdefault("TENANT_JWT_ISSUER", "memberspace-test")
os.environ.setdefault("APP_DB_ROLE", "app_tenant")
os.environ.setdefault("APP_DB_ROLE_PASSWORD", "app_tenant_pw")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://app_tenant:app_tenant_pw@127.0.0.1:55433/qa_2941",
)
os.environ.setdefault(
    "ADMIN_DATABASE_URL",
    "postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55433/qa_2941",
)

ROOT = Path(__file__).resolve().parent.parent
ADMIN_URL = os.environ["ADMIN_DATABASE_URL"]

from app.main import create_app  # noqa: E402
from app.tenant.context import clear_tenant  # noqa: E402
from app.tenant.filters import filter_switch  # noqa: E402
from tests.support import seed  # noqa: E402


@pytest.fixture(scope="session")
def admin_engine() -> Iterator[Engine]:
    """Owner engine; rebuilds the schema and applies every migration once."""

    engine = create_engine(ADMIN_URL, future=True)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO public"))
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env=os.environ.copy(),
    )
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def data(admin_engine: Engine) -> Iterator[None]:
    """Reset the two fictional groups before every test."""

    clear_tenant()
    filter_switch.enabled = True
    with admin_engine.begin() as conn:
        seed(conn)
    yield
    clear_tenant()
    filter_switch.enabled = True


@pytest.fixture
def client(data: None) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client
