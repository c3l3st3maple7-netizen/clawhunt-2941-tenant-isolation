"""initial business schema

Revision ID: 0001
Revises:
Create Date: 2026-12-09

Business tables of the member-space platform. Every tenant-scoped table carries
``org_id`` (group), ``site_id`` (club house), ``created_by`` and a soft-delete
``deleted_at``; money is an integer number of fen. Row level security is added in
revision 0002.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _tenant_columns() -> list[sa.Column[sa.types.TypeEngine[object]]]:
    return [
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
    )

    op.create_table(
        "members",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=False),
        sa.Column("balance_fen", sa.BigInteger(), nullable=False),
        *_tenant_columns(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_members")),
    )
    op.create_index(op.f("ix_members_org_id"), "members", ["org_id"], unique=False)
    op.create_index("ix_members_org_id_tier", "members", ["org_id", "tier"], unique=False)

    op.create_table(
        "sites",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        *_tenant_columns(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sites")),
    )
    op.create_index(op.f("ix_sites_org_id"), "sites", ["org_id"], unique=False)
    op.create_index(
        "ix_sites_org_id_is_primary", "sites", ["org_id", "is_primary"], unique=False
    )

    op.create_table(
        "member_notes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("member_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.String(length=2000), nullable=False),
        *_tenant_columns(),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("fk_member_notes_member_id_members"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member_notes")),
    )
    op.create_index("ix_member_notes_member_id", "member_notes", ["member_id"], unique=False)
    op.create_index(op.f("ix_member_notes_org_id"), "member_notes", ["org_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_member_notes_org_id"), table_name="member_notes")
    op.drop_index("ix_member_notes_member_id", table_name="member_notes")
    op.drop_table("member_notes")
    op.drop_index("ix_sites_org_id_is_primary", table_name="sites")
    op.drop_index(op.f("ix_sites_org_id"), table_name="sites")
    op.drop_table("sites")
    op.drop_index("ix_members_org_id_tier", table_name="members")
    op.drop_index(op.f("ix_members_org_id"), table_name="members")
    op.drop_table("members")
    op.drop_table("organizations")
