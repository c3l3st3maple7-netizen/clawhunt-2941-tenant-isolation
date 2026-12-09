"""row level security and the unprivileged application role

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09

Second line of defence. The application connects as ``APP_DB_ROLE``, a role that is
neither the table owner nor ``BYPASSRLS``. Each request pins ``app.org_id`` per
transaction (``SET LOCAL`` semantics) and the policy compares ``org_id`` with it.

The database carries a default ``app.org_id`` of the nil UUID, so a connection that
forgot to pin a group reads **no rows** instead of failing or reading everything.
"""

from __future__ import annotations

import os
import re

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = ("sites", "members", "member_notes")
NIL_ORG_ID = "00000000-0000-0000-0000-000000000000"

_APP_ROLE = os.environ.get("APP_DB_ROLE", "app_tenant")
_APP_ROLE_PASSWORD = os.environ.get("APP_DB_ROLE_PASSWORD", "app_tenant_pw")

if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", _APP_ROLE):
    raise RuntimeError(f"APP_DB_ROLE is not a valid PostgreSQL identifier: {_APP_ROLE!r}")


def _literal(value: str) -> str:
    """Quote a string for a DO block (the role/password cannot be bind parameters)."""

    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    role = _APP_ROLE
    password = _literal(_APP_ROLE_PASSWORD)

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {_literal(role)}) THEN
                CREATE ROLE {role} LOGIN PASSWORD {password};
            ELSE
                ALTER ROLE {role} WITH LOGIN PASSWORD {password};
            END IF;
        END
        $$;
        """
    )
    op.execute(
        f"ALTER ROLE {role} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;"
    )
    op.execute(
        f"DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO {role}', "
        "current_database()); END $$;"
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TENANT_TABLES)} TO {role};")
    op.execute(f"REVOKE ALL ON {', '.join(TENANT_TABLES)} FROM PUBLIC;")

    # Any session that did not pin a group reads the nil UUID: no rows, no error.
    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format('ALTER DATABASE %I SET app.org_id = %L',
                           current_database(), {_literal(NIL_ORG_ID)});
        END
        $$;
        """
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        # FORCE also applies the policy to the table owner; only superusers bypass it,
        # and the application never connects as one.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table} FOR ALL
                USING (org_id = current_setting('app.org_id')::uuid)
                WITH CHECK (org_id = current_setting('app.org_id')::uuid);
            """
        )


def downgrade() -> None:
    role = _APP_ROLE
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
        op.execute(f"REVOKE ALL ON {table} FROM {role};")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {role};")
    op.execute(
        f"DO $$ BEGIN EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM {role}', current_database()); END $$;"
    )
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('ALTER DATABASE %I RESET app.org_id', current_database());
        END
        $$;
        """
    )
    op.execute(f"DROP ROLE IF EXISTS {role};")
