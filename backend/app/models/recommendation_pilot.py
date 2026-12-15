"""Private, account-scoped state for the recommendation pilot."""

from datetime import datetime, timedelta
from secrets import token_hex
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import UpdatedAtMixin, UUIDPrimaryKeyMixin

EXPOSURE_RETENTION = timedelta(days=30)
RECEIPT_TTL = timedelta(minutes=15)


class RecommendationSettings(UpdatedAtMixin, Base):
    __tablename__ = "recommendation_settings"
    __table_args__ = (
        CheckConstraint("receipt_key ~ '^[0-9a-f]{64}$'", name="receipt_key_format"),
        CheckConstraint("contribute = (contribution_since IS NOT NULL)", name="consent_window"),
        CheckConstraint("NOT track_displays OR personalized", name="tracking_requires_personal"),
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    personalized: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    track_displays: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    contribute: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    contribution_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receipt_key: Mapped[str] = mapped_column(String(64), default=lambda: token_hex(32))


class RecommendationExposure(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "recommendation_exposures"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "receipt_id", "position", name="uq_recommendation_exposures_position"
        ),
        CheckConstraint("position BETWEEN 0 AND 3", name="position_range"),
        CheckConstraint(
            "strategy IN ('baseline-v1', 'featured-v1', 'content-v2') "
            "AND artifact_version = strategy AND policy = 'local-v1'",
            name="supported_pilot",
        ),
        Index("ix_recommendation_exposures_displayed", "displayed_at", "id"),
        Index("ix_recommendation_exposures_member", "user_id", "displayed_at", "id"),
    )

    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey("users.id", ondelete="CASCADE"))
    receipt_id: Mapped[UUID] = mapped_column(Uuid())
    position: Mapped[int] = mapped_column(SmallInteger)
    strategy: Mapped[str] = mapped_column(String(32))
    artifact_version: Mapped[str] = mapped_column(String(32))
    policy: Mapped[str] = mapped_column(String(32))
    recipe_version_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("recipe_versions.id", ondelete="RESTRICT")
    )
    contribute: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    displayed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecommendationDismissal(Base):
    __tablename__ = "recommendation_dismissals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["recipe_id", "recipe_version_id"],
            ["recipe_editions.recipe_id", "recipe_editions.recipe_version_id"],
            name="fk_recommendation_dismissals_exact_edition",
            ondelete="RESTRICT",
        ),
        CheckConstraint("reason IN ('taste', 'diet', 'seen')", name="supported_reason"),
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    recipe_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    recipe_version_id: Mapped[UUID] = mapped_column(Uuid())
    reason: Mapped[str | None] = mapped_column(String(8))
    dismissed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
