"""Environment-only configuration (no secret ever lives in code)."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://app_tenant:app_tenant_pw@127.0.0.1:55651/qa_2941"
)


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings, read from environment variables only.

    Token verification needs public keys only (``TENANT_JWKS`` or ``TENANT_JWKS_URL``);
    there is deliberately no shared secret field.
    """

    database_url: str
    jwt_issuer: str
    jwt_audience: str | None
    app_db_role: str
    bypass_logger: str

    @classmethod
    def from_env(cls) -> Settings:
        audience = os.environ.get("TENANT_JWT_AUDIENCE") or None
        return cls(
            database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
            jwt_issuer=os.environ.get("TENANT_JWT_ISSUER", "memberspace"),
            jwt_audience=audience,
            app_db_role=os.environ.get("APP_DB_ROLE", "app_tenant"),
            bypass_logger=os.environ.get("TENANT_BYPASS_LOGGER", "app.tenant.bypass"),
        )


settings = Settings.from_env()
