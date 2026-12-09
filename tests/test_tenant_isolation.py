"""Acceptance criterion 1 — group A never reads or writes group B through the ORM.

Covers the five required paths: query, update, delete, bulk query and joinedload;
plus INSERT auto-fill and refusal to move a row into another group.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, Engine, delete, or_, select, text, update
from sqlalchemy.orm import joinedload

from app.models import Member, MemberNote
from app.tenant.errors import TenantIsolationError
from tests.support import (
    MEMBER_A,
    MEMBER_B,
    ORG_A,
    ORG_B,
    SITE_A1,
    SITE_B1,
    USER_A,
    USER_B,
    tenant_session,
)


def _names(rows: Any) -> set[str]:
    return {row.name for row in rows}


def _org_of(engine: Engine, member_id: Any) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT org_id FROM members WHERE id = :id"), {"id": member_id}
            ).scalar_one()
        )


# ---------------------------------------------------------------- query (path 1)


def test_query_returns_only_own_group() -> None:
    with tenant_session() as session:
        rows = session.scalars(select(Member)).all()
    assert len(rows) == 3
    assert {row.org_id for row in rows} == {ORG_A}
    assert _names(rows) == {"Aurora Metals", "Aurora Logistics", "Aurora Studio"}


def test_get_other_group_row_returns_none() -> None:
    with tenant_session() as session:
        assert session.get(Member, MEMBER_B[0]) is None
        assert session.get(Member, MEMBER_B[2]) is None


def test_tenant_switch_between_queries_is_not_cached() -> None:
    """A -> B -> A in one process: the criterion must follow the context every time."""

    with tenant_session() as session:
        first_a = _names(session.scalars(select(Member)))
    with tenant_session(
        org_id=ORG_B, user_id=USER_B, site_id=SITE_B1, site_ids=(SITE_B1,)
    ) as session:
        first_b = _names(session.scalars(select(Member)))
    with tenant_session() as session:
        second_a = _names(session.scalars(select(Member)))

    assert first_a == {"Aurora Metals", "Aurora Logistics", "Aurora Studio"}
    assert first_b == {"Borealis Foods", "Borealis Travel", "Borealis Media"}
    assert first_a == second_a
    assert first_a.isdisjoint(first_b)


# --------------------------------------------------------------- update (path 2)


def test_update_other_group_affects_zero_rows(admin_engine: Engine) -> None:
    with tenant_session() as session:
        result = cast(
            CursorResult[Any],
            session.execute(update(Member).where(Member.id == MEMBER_B[0]).values(tier="vip")),
        )
        assert result.rowcount == 0

    with admin_engine.connect() as conn:
        tier = conn.execute(
            text("SELECT tier FROM members WHERE id = :id"), {"id": MEMBER_B[0]}
        ).scalar_one()
    assert tier == "gold"


def test_update_own_group_affects_one_row() -> None:
    with tenant_session() as session:
        result = cast(
            CursorResult[Any],
            session.execute(update(Member).where(Member.id == MEMBER_A[0]).values(tier="vip")),
        )
        assert result.rowcount == 1


def test_update_and_delete_sql_carry_an_explicit_org_filter() -> None:
    """The DML restriction is an explicit WHERE, not only loader criteria."""

    from sqlalchemy import event

    from app.db import get_engine

    captured: list[str] = []

    def _capture(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        captured.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        with tenant_session() as session:
            session.execute(update(Member).where(Member.id == MEMBER_A[0]).values(tier="gold"))
            session.execute(delete(Member).where(Member.id == MEMBER_A[2]))
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    dml = [stmt for stmt in captured if stmt.lstrip().upper().startswith(("UPDATE", "DELETE"))]
    assert len(dml) == 2
    assert all("org_id" in stmt.lower() for stmt in dml)


# --------------------------------------------------------------- delete (path 3)


def test_delete_other_group_affects_zero_rows(admin_engine: Engine) -> None:
    with tenant_session() as session:
        result = cast(
            CursorResult[Any], session.execute(delete(Member).where(Member.id == MEMBER_B[1]))
        )
        assert result.rowcount == 0

    with admin_engine.connect() as conn:
        remaining = conn.execute(
            text("SELECT count(*) FROM members WHERE id = :id"), {"id": MEMBER_B[1]}
        ).scalar_one()
    assert remaining == 1


# ---------------------------------------------------------- bulk query (path 4)


def test_bulk_query_with_or_filter_stays_inside_group() -> None:
    statement = select(Member).where(
        or_(Member.tier == "gold", Member.name.like("Aurora%"))
    )
    with tenant_session() as session:
        names_a = _names(session.scalars(statement))
    with tenant_session(
        org_id=ORG_B, user_id=USER_B, site_id=SITE_B1, site_ids=(SITE_B1,)
    ) as session:
        names_b = _names(session.scalars(statement))

    assert names_a == {"Aurora Metals", "Aurora Logistics", "Aurora Studio"}
    # group B: only the gold member matches; the silver/standard ones do not
    assert names_b == {"Borealis Foods"}


def test_bulk_scalars_with_limit_and_offset() -> None:
    with tenant_session() as session:
        rows = session.scalars(select(Member).order_by(Member.name).limit(10)).all()
    assert len(rows) == 3
    assert all(row.org_id == ORG_A for row in rows)


# ------------------------------------------------------ joinedload (path 5)


def test_joinedload_filters_related_rows(admin_engine: Engine) -> None:
    # A note of group B wrongly attached to an A member must stay invisible to A.
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO member_notes (id, org_id, site_id, member_id, body) VALUES "
                "(gen_random_uuid(), :b, NULL, :member, 'leaked Borealis note')"
            ),
            {"b": ORG_B, "member": MEMBER_A[1]},
        )

    with tenant_session() as session:
        member = session.scalars(
            select(Member).options(joinedload(Member.notes)).where(Member.id == MEMBER_A[1])
        ).unique().one()
        assert member.name == "Aurora Logistics"
        assert member.notes == []
        assert all(note.org_id == ORG_A for note in member.notes)

    with tenant_session() as session:
        members = session.scalars(select(Member).options(joinedload(Member.notes))).unique().all()
        notes = [note for member in members for note in member.notes]
    assert {note.org_id for note in notes} == {ORG_A}
    assert len(notes) == 3
    assert all("Borealis" not in note.body for note in notes)


def test_joinedload_of_other_group_member_is_empty() -> None:
    with tenant_session() as session:
        member = session.scalars(
            select(Member).options(joinedload(Member.notes)).where(Member.id == MEMBER_B[0])
        ).unique().one_or_none()
    assert member is None

    with tenant_session() as session:
        notes = session.scalars(
            select(MemberNote).where(MemberNote.member_id == MEMBER_B[0])
        ).all()
    assert notes == []


def test_selectinload_filters_related_rows(admin_engine: Engine) -> None:
    from sqlalchemy.orm import selectinload

    with admin_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO member_notes (id, org_id, site_id, member_id, body) VALUES "
                "(gen_random_uuid(), :b, NULL, :member, 'selectin leak')"
            ),
            {"b": ORG_B, "member": MEMBER_A[2]},
        )

    with tenant_session() as session:
        member = session.scalars(
            select(Member).options(selectinload(Member.notes)).where(Member.id == MEMBER_A[2])
        ).one()
        assert [note.body for note in member.notes] == ["Asked about the SOP workbench"]
        assert all(note.org_id == ORG_A for note in member.notes)


def test_core_table_select_is_restricted_too() -> None:
    with tenant_session() as session:
        rows = session.execute(select(Member.__table__)).all()
    assert len(rows) == 3
    assert {row.org_id for row in rows} == {ORG_A}


def test_soft_deleted_rows_disappear_but_stay_in_the_table(admin_engine: Engine) -> None:
    with tenant_session() as session:
        member = session.get(Member, MEMBER_A[2])
        assert member is not None
        from datetime import UTC, datetime

        member.deleted_at = datetime.now(UTC)
        session.flush()

    with tenant_session() as session:
        assert session.get(Member, MEMBER_A[2]) is None
        remaining = session.scalars(select(Member)).all()
    assert len(remaining) == 2

    with admin_engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM members WHERE id = :id"), {"id": MEMBER_A[2]}
            ).scalar_one()
            == 1
        )


# --------------------------------------------------------------- insert rules


def test_insert_fills_org_site_and_created_by() -> None:
    with tenant_session() as session:
        member = Member(name="Aurora New Lead", tier="silver")
        session.add(member)
        session.flush()
        assert member.org_id == ORG_A
        assert member.created_by == USER_A
        assert member.site_id == SITE_A1


def test_insert_for_another_group_is_refused() -> None:
    with pytest.raises(TenantIsolationError):
        with tenant_session() as session:
            session.add(Member(name="Sneaky", org_id=ORG_B))
            session.flush()


def test_update_cannot_move_row_to_another_group() -> None:
    with pytest.raises(TenantIsolationError):
        with tenant_session() as session:
            member = session.get(Member, MEMBER_A[0])
            assert member is not None
            member.org_id = ORG_B
            session.flush()

    # the row still belongs to group A
    with tenant_session() as session:
        assert session.get(Member, MEMBER_A[0]) is not None


# ------------------------------------------------- registry and legacy API


def test_every_mapped_model_with_org_id_is_tenant_scoped() -> None:
    from app.models import TENANT_TABLES, Base, tenant_models

    registered = set(tenant_models())
    discovered = {
        mapper.class_ for mapper in Base.registry.mappers if hasattr(mapper.class_, "org_id")
    }
    assert discovered == registered
    assert {model.__tablename__ for model in registered} == TENANT_TABLES


def test_legacy_query_api_is_filtered_too() -> None:
    with tenant_session() as session:
        rows = session.query(Member).all()
        assert len(rows) == 3
        assert {row.org_id for row in rows} == {ORG_A}
        assert session.query(Member).filter(Member.id == MEMBER_B[0]).first() is None
