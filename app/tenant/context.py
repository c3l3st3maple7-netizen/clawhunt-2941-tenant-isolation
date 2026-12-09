"""Request-scoped tenant context held in a :mod:`contextvars` variable.

The context is resolved once per request by the middleware and read by the ORM
listener and the RLS helper. It is never passed around as a function argument, so a
forgotten parameter cannot silently drop the tenant.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import UUID

from app.tenant.errors import TenantContextMissing

_NIL_ORG_ID = UUID(int=0)


@dataclass(frozen=True, slots=True)
class TenantContext:
    """The resolved tenant of the current request/job."""

    org_id: UUID
    user_id: UUID
    site_id: UUID
    site_ids: tuple[UUID, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.org_id == _NIL_ORG_ID:
            raise ValueError("org_id must be a real group UUID, not the nil UUID")


_CONTEXT: ContextVar[TenantContext | None] = ContextVar("tenant_context", default=None)


def get_tenant() -> TenantContext | None:
    """Return the current tenant, or ``None`` outside a tenant scope."""

    return _CONTEXT.get()


def require_tenant() -> TenantContext:
    """Return the current tenant or raise :class:`TenantContextMissing`."""

    tenant = _CONTEXT.get()
    if tenant is None:
        raise TenantContextMissing("request")
    return tenant


def current_org_id() -> UUID | None:
    """Return the current ``org_id`` (used by the ORM criteria)."""

    tenant = _CONTEXT.get()
    return None if tenant is None else tenant.org_id


@contextmanager
def tenant_context(tenant: TenantContext) -> Iterator[TenantContext]:
    """Bind ``tenant`` for the duration of the block."""

    token = _CONTEXT.set(tenant)
    try:
        yield tenant
    finally:
        _CONTEXT.reset(token)


def clear_tenant() -> None:
    """Drop any tenant binding (used between requests in tests)."""

    _CONTEXT.set(None)


__all__ = [
    "TenantContext",
    "clear_tenant",
    "current_org_id",
    "get_tenant",
    "require_tenant",
    "tenant_context",
]
