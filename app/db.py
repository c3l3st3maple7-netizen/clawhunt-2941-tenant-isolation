"""Database engine and session factory.

The application connects as the *app role* (``APP_DB_ROLE``), which is neither the
table owner nor ``BYPASSRLS``. Migrations connect separately with an owner URL.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.tenant.rls import set_local_org

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None


def get_engine() -> Engine:
    """Return the process-wide engine for the application role."""

    global _engine, _engine_url
    if _engine is None or _engine_url != settings.database_url:
        if _engine is not None:
            _engine.dispose()
        _engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
        _engine_url = settings.database_url
    return _engine


def get_sessionmaker() -> sessionmaker[Session]:
    """Return the process-wide session factory."""

    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


def dispose() -> None:
    """Dispose the engine (used by tests and application shutdown)."""

    global _engine, _session_factory, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None


@contextmanager
def session_scope(*, tenant_org_id: UUID | None = None) -> Iterator[Session]:
    """Open a session, pinning ``app.org_id`` for the transaction when given."""

    session = get_sessionmaker()()
    try:
        if tenant_org_id is not None:
            set_local_org(session, tenant_org_id)
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


__all__ = ["dispose", "get_engine", "get_sessionmaker", "session_scope"]
