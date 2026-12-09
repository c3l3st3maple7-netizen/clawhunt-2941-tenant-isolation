"""Errors raised by the tenant-isolation layers.

A missing tenant is a loud, typed failure: business data must never be served
"because nobody set a tenant".
"""

from __future__ import annotations

from uuid import UUID


class TenantError(RuntimeError):
    """Base class for tenant-isolation failures."""


class TenantContextMissing(TenantError):
    """Raised when tenant-scoped data is accessed without a ``TenantContext``."""

    def __init__(self, tables: str | None = None) -> None:
        self.tables = tables or "unknown"
        super().__init__(
            "tenant context is missing while accessing tenant-scoped table(s) "
            f"[{self.tables}]: set a TenantContext (HTTP request or tenant_context()) "
            "before touching business tables"
        )


class TenantIsolationError(TenantError):
    """Raised on an attempt to write data into another tenant."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class TokenInvalid(TenantError):
    """Raised when the access token cannot be verified or decoded."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"access token rejected: {reason}")


class TokenConfigError(TenantError):
    """Raised when token verification is misconfigured (no JWKS, unreachable JWKS)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"token verification is not configured: {reason}")


class SiteForbidden(TenantError):
    """Raised when ``X-Site-Id`` is not one of the caller's sites."""

    def __init__(self, site_id: UUID) -> None:
        self.site_id = site_id
        super().__init__(f"site {site_id} is not accessible to this user")


__all__ = [
    "SiteForbidden",
    "TenantContextMissing",
    "TenantError",
    "TenantIsolationError",
    "TokenConfigError",
    "TokenInvalid",
]
