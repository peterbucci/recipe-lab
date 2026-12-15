"""Distinguish content-v2 displays from the baseline and Featured."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0039"
down_revision: str | None = "20261214_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("supported_pilot", "recommendation_exposures", type_="check")
    op.create_check_constraint(
        "supported_pilot",
        "recommendation_exposures",
        "strategy IN ('baseline-v1', 'featured-v1', 'content-v2') "
        "AND artifact_version = strategy AND policy = 'local-v1'",
    )


def downgrade() -> None:
    # Serving can switch back immediately. Keep the actual strategy on retained displays.
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM recommendation_exposures WHERE strategy = 'content-v2')"
        )
    ):
        raise RuntimeError("Cannot downgrade while content-v2 displays are retained.")
    op.drop_constraint("supported_pilot", "recommendation_exposures", type_="check")
    op.create_check_constraint(
        "supported_pilot",
        "recommendation_exposures",
        "strategy IN ('baseline-v1', 'featured-v1') AND artifact_version = strategy "
        "AND policy = 'local-v1'",
    )
