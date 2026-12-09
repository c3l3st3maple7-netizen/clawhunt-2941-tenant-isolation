"""Business models of the member-space platform.

Every tenant-scoped table carries ``org_id`` (group) and ``site_id`` (club house), a
``created_by`` audit column and a soft-delete ``deleted_at``; money is stored as an
integer number of fen (cents).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TenantScoped:
    """Mixin marking a model as tenant-scoped.

    The ORM listener (``app.tenant.filters``) looks for this flag, and the RLS
    migration enables row level security on every table whose model has it.
    """

    __tenant_scoped__ = True

    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Organization(Base):
    """A member group (集团). Not tenant-scoped: it is the tenant itself."""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Site(Base, TenantScoped):
    """A club house (会所). Always belongs to exactly one group."""

    __tablename__ = "sites"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (Index("ix_sites_org_id_is_primary", "org_id", "is_primary"),)


class Member(Base, TenantScoped):
    """A member company contact record (the core business table)."""

    __tablename__ = "members"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="standard")
    balance_fen: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    notes: Mapped[list[MemberNote]] = relationship(
        back_populates="member", cascade="all, delete-orphan", lazy="raise"
    )

    __table_args__ = (Index("ix_members_org_id_tier", "org_id", "tier"),)


class MemberNote(Base, TenantScoped):
    """A follow-up note attached to a member (used for the joinedload path)."""

    __tablename__ = "member_notes"

    id: Mapped[uuid.UUID] = _uuid_pk()
    member_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("members.id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(String(2000), nullable=False)
    member: Mapped[Member] = relationship(back_populates="notes", lazy="raise")

    __table_args__ = (Index("ix_member_notes_member_id", "member_id"),)


TENANT_MODELS: tuple[type[Base], ...] = (Site, Member, MemberNote)
TENANT_TABLES = frozenset(model.__tablename__ for model in TENANT_MODELS)


def tenant_models() -> tuple[type[Base], ...]:
    """Every mapped class that carries the tenant mixin (discovered, not hard-coded)."""

    return tuple(
        mapper.class_
        for mapper in Base.registry.mappers
        if getattr(mapper.class_, "__tenant_scoped__", False)
    )

__all__ = [
    "Base",
    "Member",
    "MemberNote",
    "Organization",
    "Site",
    "TENANT_MODELS",
    "TENANT_TABLES",
    "TenantScoped",
    "tenant_models",
]
