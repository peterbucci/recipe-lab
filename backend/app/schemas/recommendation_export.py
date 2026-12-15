from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

EXPORT_PAGE_SIZE = 100


class ExposureExport(BaseModel):
    position: int
    strategy: str
    artifact_version: str
    policy: str
    recipe_version_id: UUID
    contribute: bool
    displayed_at: datetime
    undone_at: datetime | None


class DismissalExport(BaseModel):
    recipe_id: UUID
    recipe_version_id: UUID
    reason: str | None
    dismissed_at: datetime


class RecommendationExport(BaseModel):
    """One member's private pilot data. Never include a receipt or signing material."""

    personalized: bool
    track_displays: bool
    contribute: bool
    contribution_since: datetime | None
    updated_at: datetime | None
    exposures: list[ExposureExport] = Field(max_length=EXPORT_PAGE_SIZE)
    dismissals: list[DismissalExport] = Field(max_length=EXPORT_PAGE_SIZE)
    page: int
    has_more: bool
