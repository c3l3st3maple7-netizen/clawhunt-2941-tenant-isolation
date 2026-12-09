"""Tenant isolation package (S2-IAM-002)."""

from app.tenant.context import (
    TenantContext,
    clear_tenant,
    current_org_id,
    get_tenant,
    require_tenant,
    tenant_context,
)
from app.tenant.errors import (
    SiteForbidden,
    TenantContextMissing,
    TenantError,
    TenantIsolationError,
    TokenInvalid,
)
from app.tenant.filters import bypass_tenant_filter, filter_switch
from app.tenant.rls import set_local_org
from app.tenant.token import Claims, decode

__all__ = [
    "Claims",
    "SiteForbidden",
    "TenantContext",
    "TenantContextMissing",
    "TenantError",
    "TenantIsolationError",
    "TokenInvalid",
    "bypass_tenant_filter",
    "clear_tenant",
    "current_org_id",
    "decode",
    "filter_switch",
    "get_tenant",
    "require_tenant",
    "set_local_org",
    "tenant_context",
]
