"""Acceptance criterion 4 — no tenant context must raise, never return data.

Also covers the explicit escape hatch: one log line per use, and RLS still applies.
"""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import get_sessionmaker
from app.models import Member
from app.tenant.context import get_tenant
from app.tenant.errors import TenantContextMissing, TenantIsolationError
from app.tenant.filters import bypass_tenant_filter
from app.tenant.rls import set_local_org
from tests.support import ORG_A, ORG_B


def test_select_without_tenant_raises_naming_the_table() -> None:
    with get_sessionmaker()() as session:
        with pytest.raises(TenantContextMissing) as excinfo:
            session.scalars(select(Member)).all()
        session.rollback()

    assert "members" in str(excinfo.value)
    assert isinstance(excinfo.value, RuntimeError)


def test_session_get_without_tenant_raises() -> None:
    with get_sessionmaker()() as session:
        with pytest.raises(TenantContextMissing):
            session.get(Member, ORG_A)
        session.rollback()


def test_missing_tenant_also_blocks_updates() -> None:
    from sqlalchemy import update

    with get_sessionmaker()() as session:
        with pytest.raises(TenantContextMissing):
            session.execute(update(Member).values(tier="vip"))
        session.rollback()


def test_no_tenant_in_clean_context() -> None:
    assert get_tenant() is None


def test_bypass_writes_exactly_one_log_line(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=settings.bypass_logger):
        with bypass_tenant_filter("nightly reconciliation"):
            pass

    records = [record for record in caplog.records if record.name == settings.bypass_logger]
    assert len(records) == 1
    assert "nightly reconciliation" in records[0].getMessage()


def test_bypass_does_not_disable_rls() -> None:
    with bypass_tenant_filter("nightly reconciliation"):
        with get_sessionmaker()() as session:
            set_local_org(session, ORG_A)
            rows = session.scalars(select(Member)).all()
            assert len(rows) == 3
            assert {row.org_id for row in rows} == {ORG_A}
            session.rollback()


def test_system_job_pins_one_org_at_a_time() -> None:
    seen: dict[object, set[object]] = {}
    with bypass_tenant_filter("per-org rollup"):
        for org_id in (ORG_A, ORG_B):
            with get_sessionmaker()() as session:
                set_local_org(session, org_id)
                seen[org_id] = {row.org_id for row in session.scalars(select(Member))}
                session.rollback()

    assert seen[ORG_A] == {ORG_A}
    assert seen[ORG_B] == {ORG_B}


def test_bypass_insert_requires_explicit_org() -> None:
    with bypass_tenant_filter("bulk import"):
        with get_sessionmaker()() as session:
            set_local_org(session, ORG_A)
            session.add(Member(name="No org given"))
            with pytest.raises(TenantIsolationError):
                session.flush()
            session.rollback()


def test_missing_tenant_is_not_silently_empty() -> None:
    """The failure must be an exception, not an empty result set."""

    with get_sessionmaker()() as session:
        try:
            rows = session.scalars(select(Member)).all()
        except TenantContextMissing:
            rows = None
        session.rollback()
    assert rows is None
