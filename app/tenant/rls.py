"""Second line of defence: PostgreSQL row level security.

Every request transaction pins the current group in the transaction-local setting
``app.org_id`` (equivalent to ``SET LOCAL app.org_id = '<uuid>'``). The application
connects as a role that is neither the table owner nor ``BYPASSRLS``, so the policy

    USING (org_id = current_setting('app.org_id')::uuid)

applies even when the ORM filter is bypassed or a hand-written query is used.

The migration gives the database a default ``app.org_id`` of the nil UUID, so a
connection that forgot to pin a group reads zero rows instead of failing or, worse,
reading everything.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

APP_ORG_SETTING = "app.org_id"
NIL_ORG_ID = UUID(int=0)


def set_local_org(session: Session, org_id: UUID) -> None:
    """Pin ``app.org_id`` for the current transaction (``SET LOCAL`` semantics)."""

    if org_id == NIL_ORG_ID:
        raise ValueError("org_id must be a real group UUID, not the nil UUID")
    # set_config(name, value, is_local=true) == SET LOCAL app.org_id = '<uuid>' and,
    # unlike SET, accepts a bind parameter for the value.
    session.execute(
        text("SELECT set_config(:setting, :org_id, true)"),
        {"setting": APP_ORG_SETTING, "org_id": str(org_id)},
    )


def current_local_org(session: Session) -> UUID | None:
    """Read back the pinned group of the current transaction."""

    value = session.execute(
        text("SELECT current_setting(:setting, true)"), {"setting": APP_ORG_SETTING}
    ).scalar_one()
    if value is None or str(value).strip() == "":
        return None
    return UUID(str(value))


def rls_policy_sql(table: str) -> str:
    """The exact policy DDL applied by the migration (kept here for documentation)."""

    return (
        f'CREATE POLICY tenant_isolation ON {table} FOR ALL '
        f"USING (org_id = current_setting('app.org_id')::uuid) "
        f"WITH CHECK (org_id = current_setting('app.org_id')::uuid);"
    )


__all__ = [
    "APP_ORG_SETTING",
    "NIL_ORG_ID",
    "current_local_org",
    "rls_policy_sql",
    "set_local_org",
]
