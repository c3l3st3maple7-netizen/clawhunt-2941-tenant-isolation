"""Member endpoints demonstrating tenant-filtered reads and writes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import current_tenant, db_session
from app.models import Member
from app.tenant.context import TenantContext

router = APIRouter(prefix="/api/v1", tags=["members"])

SessionDep = Annotated[Session, Depends(db_session)]
TenantDep = Annotated[TenantContext, Depends(current_tenant)]


class WhoAmI(BaseModel):
    org_id: UUID
    user_id: UUID
    site_id: UUID
    site_ids: list[UUID]


class NoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    member_id: UUID
    body: str


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    site_id: UUID | None
    name: str
    tier: str
    balance_fen: int
    created_by: UUID | None


class MemberDetailOut(MemberOut):
    notes: list[NoteOut] = Field(default_factory=list)


class MemberCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    tier: str = Field(default="standard", max_length=32)
    balance_fen: int = Field(default=0, ge=0)


class MemberUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    tier: str | None = Field(default=None, max_length=32)
    balance_fen: int | None = Field(default=None, ge=0)


def _not_found() -> HTTPException:
    # 404 for "does not exist" and "exists in another group" alike: no existence leak.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")


@router.get("/whoami", response_model=WhoAmI)
def whoami(tenant: TenantDep) -> WhoAmI:
    return WhoAmI(
        org_id=tenant.org_id,
        user_id=tenant.user_id,
        site_id=tenant.site_id,
        site_ids=list(tenant.site_ids),
    )


@router.get("/members", response_model=list[MemberOut])
def list_members(
    session: SessionDep,
    tier: str | None = Query(default=None, max_length=32),
) -> list[Member]:
    statement = select(Member).order_by(Member.name)
    if tier is not None:
        statement = statement.where(Member.tier == tier)
    return list(session.scalars(statement))


@router.get("/members/{member_id}", response_model=MemberOut)
def get_member(member_id: UUID, session: SessionDep) -> Member:
    member = session.get(Member, member_id)
    if member is None:
        raise _not_found()
    return member


@router.get("/members/{member_id}/detail", response_model=MemberDetailOut)
def get_member_detail(member_id: UUID, session: SessionDep) -> Member:
    statement = (
        select(Member).options(joinedload(Member.notes)).where(Member.id == member_id)
    )
    member = session.scalars(statement).unique().one_or_none()
    if member is None:
        raise _not_found()
    return member


@router.post("/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def create_member(payload: MemberCreate, session: SessionDep) -> Member:
    member = Member(name=payload.name, tier=payload.tier, balance_fen=payload.balance_fen)
    session.add(member)
    session.flush()  # before_flush fills org_id / created_by
    return member


@router.patch("/members/{member_id}", response_model=MemberOut)
def update_member(member_id: UUID, payload: MemberUpdate, session: SessionDep) -> Member:
    member = session.get(Member, member_id)
    if member is None:
        raise _not_found()
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(member, field, value)
    session.flush()
    return member


@router.delete("/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(member_id: UUID, session: SessionDep) -> None:
    member = session.get(Member, member_id)
    if member is None:
        raise _not_found()
    member.deleted_at = datetime.now(UTC)
    session.flush()


__all__ = ["router"]
