"""Acceptance criterion 2 — with the ORM filter off, PostgreSQL RLS alone isolates.

Everything here runs over the application role (``DATABASE_URL``), which is neither
the owner of the tables nor a ``BYPASSRLS`` role.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine
from app.models import Member
from app.tenant.filters import filter_switch
from app.tenant.rls import NIL_ORG_ID
from tests.support import MEMBER_B, ORG_A, ORG_B, SITE_B1, USER_B, tenant_session


def _one(engine: Engine, sql: str, **params: object) -> object:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def test_rls_is_enabled_on_every_tenant_table() -> None:
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname = ANY(:names) AND relkind = 'r'"
            ),
            {"names": ["sites", "members", "member_notes"]},
        ).all()
    assert {row.relname for row in rows} == {"sites", "members", "member_notes"}
    assert all(row.relrowsecurity for row in rows)
    assert all(row.relforcerowsecurity for row in rows)


def test_policy_uses_current_setting_app_org_id() -> None:
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tablename, policyname, qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public'"
            )
        ).all()
    assert {row.tablename for row in rows} == {"sites", "members", "member_notes"}
    assert {row.policyname for row in rows} == {"tenant_isolation"}
    for row in rows:
        assert "current_setting('app.org_id'" in row.qual
        assert row.with_check is not None


def test_app_role_is_not_owner_and_cannot_bypass_rls() -> None:
    with get_engine().connect() as conn:
        role = conn.execute(
            text(
                "SELECT current_user AS role, rolsuper, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
        owner = conn.execute(
            text("SELECT tableowner FROM pg_tables WHERE tablename = 'members'")
        ).scalar_one()
    assert role.role == "app_tenant"
    assert role.rolsuper is False
    assert role.rolbypassrls is False
    assert owner != "app_tenant"


def test_rls_alone_blocks_cross_group_with_orm_filter_disabled() -> None:
    with filter_switch.disabled():
        with tenant_session() as session:
            rows = session.scalars(select(Member)).all()
            assert len(rows) == 3
            assert {row.org_id for row in rows} == {ORG_A}
            assert session.get(Member, MEMBER_B[0]) is None


def test_raw_sql_select_sees_only_the_pinned_group(admin_engine: Engine) -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(ORG_A)})
        rows = conn.execute(text("SELECT id, org_id FROM public.members")).all()
        conn.rollback()
    assert len(rows) == 3
    assert {str(row.org_id) for row in rows} == {str(ORG_A)}


def test_without_set_local_the_policy_reads_nothing(admin_engine: Engine) -> None:
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM public.members")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM public.member_notes")).scalar_one() == 0
        conn.rollback()
    # the owner still sees both groups: isolation is enforced for the app role
    with admin_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM members")).scalar_one() == 6


def test_nil_uuid_setting_reads_nothing() -> None:
    with get_engine().connect() as conn:
        conn.execute(
            text("SELECT set_config('app.org_id', :org, true)"), {"org": str(NIL_ORG_ID)}
        )
        assert conn.execute(text("SELECT count(*) FROM public.members")).scalar_one() == 0
        conn.rollback()


def test_raw_update_and_delete_of_other_group_affect_zero_rows(admin_engine: Engine) -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(ORG_A)})
        updated = conn.execute(
            text("UPDATE public.members SET tier = 'hacked' WHERE id = :id"),
            {"id": MEMBER_B[0]},
        )
        assert updated.rowcount == 0
        deleted = conn.execute(
            text("DELETE FROM public.members WHERE id = :id"), {"id": MEMBER_B[0]}
        )
        assert deleted.rowcount == 0
        conn.rollback()

    with admin_engine.connect() as conn:
        row = conn.execute(
            text("SELECT tier FROM members WHERE id = :id"), {"id": MEMBER_B[0]}
        ).one()
    assert row.tier == "gold"


def test_insert_for_another_group_violates_the_policy() -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(ORG_A)})
        with pytest.raises(DBAPIError) as excinfo:
            conn.execute(
                text(
                    "INSERT INTO public.members (id, org_id, name, tier, balance_fen) "
                    "VALUES (gen_random_uuid(), :org, 'Cross tenant', 'standard', 0)"
                ),
                {"org": str(ORG_B)},
            )
        assert "row-level security" in str(excinfo.value).lower()
        conn.rollback()


def test_own_group_still_writable_under_rls(admin_engine: Engine) -> None:
    with tenant_session(org_id=ORG_B, user_id=USER_B, site_id=SITE_B1, site_ids=(SITE_B1,)):
        pass
    with get_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(ORG_B)})
        inserted = conn.execute(
            text(
                "INSERT INTO public.members (id, org_id, name, tier, balance_fen) "
                "VALUES (gen_random_uuid(), :org, 'Borealis New', 'standard', 0) "
                "RETURNING id"
            ),
            {"org": str(ORG_B)},
        ).scalar_one()
        conn.commit()
    assert inserted is not None
