"""FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.models import Site
from app.tenant.context import TenantContext, require_tenant
from app.tenant.errors import SiteForbidden
from app.tenant.rls import set_local_org


def db_session() -> Iterator[Session]:
    """Request-scoped session with ``app.org_id`` pinned for its transaction.

    The session also re-checks that the request's site really belongs to the
    tenant. This catches an identity provider that grants a site of another group
    (the RLS policy makes that row invisible, so the request becomes 403).
    """

    tenant = require_tenant()
    session = get_sessionmaker()()
    try:
        set_local_org(session, tenant.org_id)
        site = session.execute(
            select(Site.id).where(Site.id == tenant.site_id)
        ).scalar_one_or_none()
        if site is None:
            raise SiteForbidden(tenant.site_id)
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def current_tenant() -> TenantContext:
    """The resolved tenant of this request (raises 500 if middleware was skipped)."""

    return require_tenant()


__all__ = ["current_tenant", "db_session"]
