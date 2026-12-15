"""Separate display consent from dismissals and protect Undo without a display."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0038"
down_revision: str | None = "20261214_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "recommendation_settings",
        sa.Column("track_displays", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_check_constraint(
        "tracking_requires_personal",
        "recommendation_settings",
        "NOT track_displays OR personalized",
    )
    op.add_column("recommendation_dismissals", sa.Column("restored_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    # The older application can start collection from personalization alone.
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM recommendation_settings WHERE personalized)")
    ):
        raise RuntimeError("Disable personalization before reverting display consent.")
    op.execute("DELETE FROM recommendation_dismissals WHERE restored_at IS NOT NULL")
    op.drop_column("recommendation_dismissals", "restored_at")
    op.drop_constraint("tracking_requires_personal", "recommendation_settings", type_="check")
    op.drop_column("recommendation_settings", "track_displays")
