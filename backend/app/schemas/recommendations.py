from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.config import MemberRecommendationStrategy
from app.schemas.recipes import RecipeCardSummary, RecipeSummary
from app.services.content_scoring import ContentReasonCode

MEMBER_RECOMMENDATION_LIMIT = 4


class MemberRecommendationItem(BaseModel):
    recipe: RecipeCardSummary
    reason_code: ContentReasonCode


class MemberRecommendationsResponse(BaseModel):
    version: Literal[1]
    mode: Literal["for_you", "featured", "disabled"]
    strategy: MemberRecommendationStrategy
    items: list[MemberRecommendationItem] = Field(max_length=MEMBER_RECOMMENDATION_LIMIT)
    receipt: str | None = Field(max_length=2048)


class RecommendationChoices(BaseModel):
    model_config = ConfigDict(extra="forbid")

    personalized: StrictBool
    track_displays: StrictBool = False
    contribute: StrictBool


class HiddenRecommendation(BaseModel):
    recipe_id: UUID
    title: str | None


class RecommendationSettingsResponse(RecommendationChoices):
    track_displays: StrictBool
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    collection_enabled: bool
    hidden: list[HiddenRecommendation]
    featured_receipt: str | None = Field(max_length=2048)
    featured_version_ids: list[UUID] = Field(max_length=MEMBER_RECOMMENDATION_LIMIT)


class RecommendationDisplay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receipt: str = Field(min_length=1, max_length=2048)
    position: int = Field(ge=0, lt=MEMBER_RECOMMENDATION_LIMIT, strict=True)
    recipe_version_id: UUID


class RecommendationFeedback(RecommendationDisplay):
    reason: Literal["taste", "seen", "diet"] | None = None


class RecommendationWeightsResponse(BaseModel):
    quality: Decimal = Field(
        ge=0,
        le=1,
        description="Weight of Bayesian rating quality within the global score.",
    )
    saves: Decimal = Field(
        ge=0,
        le=1,
        description="Weight of normalized active-save support within the global score.",
    )
    forks: Decimal = Field(
        ge=0,
        le=1,
        description="Weight of normalized distinct-fork support within the global score.",
    )
    views: Decimal = Field(
        ge=0,
        le=1,
        description="Weight of normalized distinct-view support within the global score.",
    )
    personalized_global: Decimal = Field(
        ge=0,
        le=1,
        description="Global-score weight when positive signed-in member history exists.",
    )
    personalized_similarity: Decimal = Field(
        ge=0,
        le=1,
        description="Ingredient-similarity weight when positive signed-in member history exists.",
    )
    quality_prior_mean: Decimal = Field(
        ge=1,
        le=5,
        description="Bayesian prior rating used for recipes with limited rating support.",
    )
    quality_prior_strength: int = Field(
        ge=1,
        description="Equivalent rating count assigned to the quality prior.",
    )


class RecommendationScoreBreakdown(BaseModel):
    quality: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Normalized Bayesian rating-quality signal.",
    )
    save_popularity: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Distinct active-save support normalized against the eligible maximum.",
    )
    fork_popularity: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Distinct-user fork support normalized against the eligible maximum.",
    )
    view_popularity: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Distinct-user view support normalized against the eligible maximum.",
    )
    global_score: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Weighted quality and popularity score before personalization.",
    )
    ingredient_similarity: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Strongest positive-history-weighted canonical-ingredient Jaccard score.",
    )


class RecipeRecommendationResponse(BaseModel):
    recipe: RecipeSummary
    score: Decimal = Field(
        ge=0,
        le=1,
        decimal_places=6,
        description="Final deterministic baseline score, serialized as a JSON string.",
    )
    components: RecommendationScoreBreakdown
    reason: str = Field(
        min_length=1,
        max_length=200,
        description="Short deterministic explanation for this recommendation.",
    )


class RecipeRecommendationsResponse(BaseModel):
    strategy: Literal["baseline-v1"] = Field(
        description="Versioned recommendation strategy used for every returned item."
    )
    personalized: bool = Field(
        description="Whether positive history from the signed-in member affected this ranking."
    )
    weights: RecommendationWeightsResponse
    items: list[RecipeRecommendationResponse]
