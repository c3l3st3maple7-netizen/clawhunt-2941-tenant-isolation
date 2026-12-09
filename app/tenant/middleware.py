"""HTTP middleware that resolves the tenant once per request.

Order of checks:

1. ``Authorization: Bearer <token>`` present → else ``401 TOKEN_MISSING``.
2. Token verified by :func:`app.tenant.token.decode` → else ``401 TOKEN_INVALID``.
3. ``X-Site-Id`` (optional) parsed → malformed gives ``422 INVALID_SITE_ID``.
4. Header site must be one of the caller's sites → else ``403 SITE_FORBIDDEN``.
   (A site of another group is 403, never 404, so existence is not leaked.)
5. No header → the caller's primary site.
6. The resulting :class:`TenantContext` is bound in a contextvar for the request.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response

from app.tenant.context import TenantContext, tenant_context
from app.tenant.errors import TokenConfigError, TokenInvalid
from app.tenant.token import decode

PUBLIC_PATHS = frozenset({"/healthz", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message})


class TenantMiddleware(BaseHTTPMiddleware):
    """Resolve bearer token → :class:`TenantContext` for every non-public request."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        header = request.headers.get("authorization", "")
        scheme, _, raw_token = header.partition(" ")
        if scheme.lower() != "bearer" or not raw_token.strip():
            return _error(401, "TOKEN_MISSING", "Authorization: Bearer <token> is required")

        try:
            claims = decode(raw_token.strip())
        except TokenInvalid as exc:
            return _error(401, "TOKEN_INVALID", exc.reason)
        except TokenConfigError as exc:
            # Misconfigured key material must never degrade into "accept anything".
            return _error(500, "TOKEN_CONFIG_ERROR", exc.reason)

        raw_site = request.headers.get("x-site-id")
        if raw_site is None or not raw_site.strip():
            site_id = claims.primary_site_id or (claims.site_ids[0] if claims.site_ids else None)
            if site_id is None:
                return _error(403, "SITE_FORBIDDEN", "the token grants no site")
        else:
            try:
                site_id = UUID(raw_site.strip())
            except ValueError:
                return _error(422, "INVALID_SITE_ID", "X-Site-Id must be a UUID")
            if site_id not in claims.site_ids:
                return _error(403, "SITE_FORBIDDEN", "X-Site-Id is not one of your sites")

        tenant = TenantContext(
            org_id=claims.org_id,
            user_id=claims.user_id,
            site_id=site_id,
            site_ids=claims.site_ids,
        )
        with tenant_context(tenant):
            return await call_next(request)


__all__ = ["PUBLIC_PATHS", "TenantMiddleware"]
