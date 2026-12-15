"""Add separate member choices, estimated displays and stable recipe dismissals.

Revision ID: 20261214_0037
Revises: 20260919_0036
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0037"
down_revision: str | None = "20260919_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # No backfill: existing accounts have no consent and no signing material.
    op.create_table(
        "recommendation_settings",
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("personalized", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contribute", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contribution_since", sa.DateTime(timezone=True)),
        sa.Column("receipt_key", sa.String(64), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("receipt_key ~ '^[0-9a-f]{64}$'", name="receipt_key_format"),
        sa.CheckConstraint("contribute = (contribution_since IS NOT NULL)", name="consent_window"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "recommendation_exposures",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("strategy", sa.String(32), nullable=False),
        sa.Column("artifact_version", sa.String(32), nullable=False),
        sa.Column("policy", sa.String(32), nullable=False),
        sa.Column("recipe_version_id", sa.Uuid(), nullable=False),
        sa.Column("contribute", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "displayed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recipe_version_id"], ["recipe_versions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "user_id", "receipt_id", "position", name="uq_recommendation_exposures_position"
        ),
        sa.CheckConstraint("position BETWEEN 0 AND 3", name="position_range"),
        sa.CheckConstraint(
            "strategy IN ('baseline-v1', 'featured-v1') AND artifact_version = strategy "
            "AND policy = 'local-v1'",
            name="supported_pilot",
        ),
    )
    op.create_index(
        "ix_recommendation_exposures_displayed", "recommendation_exposures", ["displayed_at", "id"]
    )
    op.create_index(
        "ix_recommendation_exposures_member",
        "recommendation_exposures",
        ["user_id", "displayed_at", "id"],
    )
    op.create_table(
        "recommendation_dismissals",
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("recipe_id", sa.Uuid(), primary_key=True),
        sa.Column("recipe_version_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(8)),
        sa.Column(
            "dismissed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["recipe_id", "recipe_version_id"],
            ["recipe_editions.recipe_id", "recipe_editions.recipe_version_id"],
            name="fk_recommendation_dismissals_exact_edition",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("reason IN ('taste', 'diet', 'seen')", name="supported_reason"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM recommendation_settings) "
            "OR EXISTS (SELECT 1 FROM recommendation_exposures) "
            "OR EXISTS (SELECT 1 FROM recommendation_dismissals)"
        )
    ):
        raise RuntimeError("Cannot downgrade while private recommendation pilot records exist.")
    op.drop_table("recommendation_dismissals")
    op.drop_table("recommendation_exposures")
    op.drop_table("recommendation_settings")
