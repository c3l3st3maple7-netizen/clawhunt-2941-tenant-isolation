"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.api.routes import router
from app.tenant.errors import SiteForbidden, TenantContextMissing, TenantIsolationError
from app.tenant.middleware import TenantMiddleware


def create_app() -> FastAPI:
    app = FastAPI(
        title="Membership-space platform — tenant isolation (S2-IAM-002)",
        version=__version__,
    )
    app.add_middleware(TenantMiddleware)
    app.include_router(router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.exception_handler(TenantContextMissing)
    async def _missing_tenant(_request: Request, exc: TenantContextMissing) -> JSONResponse:
        # Loud and explicit: never fall back to "select everything".
        return JSONResponse(
            status_code=500,
            content={"code": "TENANT_CONTEXT_MISSING", "message": str(exc)},
        )

    @app.exception_handler(TenantIsolationError)
    async def _isolation_violation(_request: Request, exc: TenantIsolationError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"code": "TENANT_ISOLATION_VIOLATION", "message": str(exc)},
        )

    @app.exception_handler(SiteForbidden)
    async def _site_forbidden(_request: Request, exc: SiteForbidden) -> JSONResponse:
        # The site exists but is not visible inside this group: 403, never 404.
        return JSONResponse(
            status_code=403,
            content={"code": "SITE_FORBIDDEN", "message": str(exc)},
        )

    return app


app = create_app()

__all__ = ["app", "create_app"]
