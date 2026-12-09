"""ORM-level tenant isolation (first line of defence).

Two SQLAlchemy session events do the work:

* ``do_orm_execute`` appends a ``with_loader_criteria`` restriction for every
  tenant-scoped model that appears in a SELECT / ORM UPDATE / ORM DELETE — this also
  covers ``joinedload`` and other relationship loads, and (for Core statements) an
  explicit ``WHERE org_id = :current_org``.
* ``before_flush`` fills ``org_id`` and ``created_by`` on INSERT and refuses to move a
  row into another group.

``bypass_tenant_filter()`` is the only escape from the ORM layer. It is meant for
system jobs only, and every use writes exactly one log line.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import Table, event, inspect
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql import Delete, Select, Update, visitors

from app.config import settings
from app.models import tenant_models
from app.tenant.context import get_tenant
from app.tenant.errors import TenantContextMissing, TenantIsolationError

_BYPASS_DEPTH: ContextVar[int] = ContextVar("tenant_bypass_depth", default=0)
_FILTER_ENABLED: ContextVar[bool] = ContextVar("tenant_filter_enabled", default=True)


class TenantFilterSwitch:
    """Process/context switch used by tests and incident tooling.

    ``filter_switch.enabled = False`` disables the ORM layer so the RLS layer can be
    proven on its own (acceptance criterion 2).
    """

    @property
    def enabled(self) -> bool:
        return _FILTER_ENABLED.get()

    @enabled.setter
    def enabled(self, value: bool) -> None:
        _FILTER_ENABLED.set(value)

    @contextmanager
    def disabled(self) -> Iterator[None]:
        token = _FILTER_ENABLED.set(False)
        try:
            yield
        finally:
            _FILTER_ENABLED.reset(token)


filter_switch = TenantFilterSwitch()


def bypass_depth() -> int:
    """Number of nested :func:`bypass_tenant_filter` blocks currently open."""

    return _BYPASS_DEPTH.get()


@contextmanager
def bypass_tenant_filter(reason: str = "system_job") -> Iterator[None]:
    """Explicit escape hatch for system jobs. Writes one log line per use.

    Using it does **not** disable PostgreSQL row-level security: the job must still
    ``SET LOCAL app.org_id`` per group (see ``app.tenant.rls.set_local_org``).
    """

    depth = _BYPASS_DEPTH.get() + 1
    token = _BYPASS_DEPTH.set(depth)
    logging.getLogger(settings.bypass_logger).warning(
        "tenant_filter_bypass used reason=%s depth=%d", reason, depth
    )
    try:
        yield
    finally:
        _BYPASS_DEPTH.reset(token)


def _tenant_tables_in(statement: Any) -> set[Table]:
    """Return the tenant-scoped tables referenced by ``statement``."""

    names = {model.__tablename__ for model in tenant_models()}
    return {
        element
        for element in visitors.iterate(statement)
        if isinstance(element, Table) and element.name in names
    }


def _criteria_for(model: type[Any], org_id: Any) -> Any:
    criterion = model.org_id == org_id
    deleted_at = getattr(model, "deleted_at", None)
    if deleted_at is not None:
        criterion = criterion & deleted_at.is_(None)
    return criterion


def _scope_statement(
    statement: Select[Any] | Update | Delete,
    org_id: Any,
    tables: set[Table],
    *,
    orm_statement: bool,
) -> Select[Any] | Update | Delete:
    if orm_statement:
        for model in tenant_models():
            statement = statement.options(
                with_loader_criteria(model, _criteria_for(model, org_id), include_aliases=True)
            )
        if isinstance(statement, (Update, Delete)):
            # ORM-enabled DML gets the criteria above *and* an explicit WHERE, so the
            # restriction does not depend on loader semantics at all.
            statement = _add_explicit_where(statement, org_id, tables)
        return statement

    # Core statement (e.g. ``select(Member.__table__)`` or SQL built from a table):
    # restrict every tenant table it reads.
    return _add_explicit_where(statement, org_id, tables)


def _add_explicit_where(
    statement: Select[Any] | Update | Delete, org_id: Any, tables: set[Table]
) -> Select[Any] | Update | Delete:
    for table in sorted(tables, key=lambda item: item.name):
        statement = statement.where(table.c.org_id == org_id)
        if "deleted_at" in table.c:
            statement = statement.where(table.c.deleted_at.is_(None))
    return statement


@event.listens_for(Session, "do_orm_execute")
def _tenant_do_orm_execute(state: ORMExecuteState) -> None:
    if not filter_switch.enabled or bypass_depth() > 0:
        return
    if state.is_relationship_load or state.is_column_load:
        return

    statement = state.statement
    if not isinstance(statement, (Select, Update, Delete)):
        return

    tables = _tenant_tables_in(statement)
    if not tables:
        return

    tenant = get_tenant()
    if tenant is None:
        raise TenantContextMissing(", ".join(sorted(table.name for table in tables)))

    state.statement = _scope_statement(
        statement, tenant.org_id, tables, orm_statement=bool(state.all_mappers)
    )


@event.listens_for(Session, "before_flush")
def _tenant_before_flush(session: Session, _flush_context: Any, _instances: Any) -> None:
    tenant = get_tenant()
    bypassing = bypass_depth() > 0

    for obj in session.new:
        if not getattr(obj, "__tenant_scoped__", False):
            continue
        table = type(obj).__tablename__
        if bypassing:
            if getattr(obj, "org_id", None) is None:
                raise TenantIsolationError(
                    f"system job inserting into {table} must pass org_id explicitly "
                    "while bypass_tenant_filter() is active"
                )
            continue
        if tenant is None:
            raise TenantContextMissing(table)
        current = getattr(obj, "org_id", None)
        if current is None:
            obj.org_id = tenant.org_id
        elif current != tenant.org_id:
            raise TenantIsolationError(
                f"refusing to insert into {table} for org {current}: "
                f"current tenant is {tenant.org_id}"
            )
        if getattr(obj, "created_by", None) is None:
            obj.created_by = tenant.user_id
        if getattr(obj, "site_id", None) is None and tenant.site_id is not None:
            obj.site_id = tenant.site_id

    for obj in session.dirty:
        if not getattr(obj, "__tenant_scoped__", False) or bypassing:
            continue
        history = inspect(obj).attrs.org_id.history
        if history.has_changes() and history.deleted and history.added:
            raise TenantIsolationError(
                f"refusing to move a row from org {history.deleted[0]} to {history.added[0]}"
            )


__all__ = [
    "TenantFilterSwitch",
    "bypass_depth",
    "bypass_tenant_filter",
    "filter_switch",
]
