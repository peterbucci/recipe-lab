from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.api.cache import apply_private_no_store
from app.api.dependencies import (
    OptionalAuthenticatedSessionDependency,
    RequiredAuthenticatedSessionDependency,
    SessionDependency,
    SettingsDependency,
)
from app.api.errors import ApiError
from app.api.member_context import lock_active_member_actor
from app.repositories.recipes import (
    get_public_recipe_adaptation_sources,
    get_recipe_card_engagement_aggregates,
)
from app.repositories.recommendations import current_public_recommendation_ids
from app.schemas.errors import ErrorResponse
from app.schemas.recipes import RecipeCardSummary
from app.schemas.recommendations import (
    MEMBER_RECOMMENDATION_LIMIT,
    MemberRecommendationItem,
    MemberRecommendationsResponse,
    RecipeRecommendationResponse,
    RecipeRecommendationsResponse,
    RecommendationScoreBreakdown,
    RecommendationWeightsResponse,
)
from app.services.member_recommendations import member_shelf
from app.services.recipe_responses import recipe_card_response, recipe_summary_response
from app.services.recommendation_pilot import issue_receipt, personal_settings
from app.services.recommendations import (
    BASELINE_STRATEGY,
    FORK_POPULARITY_WEIGHT,
    INGREDIENT_SIMILARITY_WEIGHT,
    MAX_RECOMMENDATIONS,
    PERSONALIZED_GLOBAL_WEIGHT,
    QUALITY_WEIGHT,
    RATING_PRIOR_MEAN,
    RATING_PRIOR_STRENGTH,
    SAVE_POPULARITY_WEIGHT,
    VIEW_POPULARITY_WEIGHT,
    recommend_recipe_versions,
)

router = APIRouter()

RECOMMENDATION_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    422: {
        "model": ErrorResponse,
        "description": "The requested recommendation limit is invalid.",
    },
    503: {
        "model": ErrorResponse,
        "description": "A recommendation dependency is temporarily unavailable.",
    },
}


@router.get(
    "/recommendations",
    response_model=RecipeRecommendationsResponse,
    responses=RECOMMENDATION_ERROR_RESPONSES,
    summary="Research preview: get deterministic baseline rankings",
    description=(
        "Research-preview API only. Home uses a separate member endpoint. "
        "Ranks recipe versions with the deterministic baseline-v1 quality, popularity, "
        "and canonical-ingredient similarity formula. Every request uses aggregate activity for "
        "publicly readable current recipe editions. Only opted-in local members receive "
        "personalized results based on their own history. Other requests load no private history."
    ),
)
def get_recommendations(
    response: Response,
    session: SessionDependency,
    authenticated: OptionalAuthenticatedSessionDependency,
    settings: SettingsDependency,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=MAX_RECOMMENDATIONS,
            description=f"Maximum results to return, up to {MAX_RECOMMENDATIONS}.",
        ),
    ] = 10,
) -> RecipeRecommendationsResponse:
    apply_private_no_store(response)
    if settings.sandbox.enabled:
        raise ApiError(
            status_code=503,
            code="sandbox_research_disabled",
            message="Research recommendations are disabled in the portfolio demo.",
            headers={"Cache-Control": "no-store"},
        )
    actor_id = None
    if (
        authenticated is not None
        and authenticated.handle
        and settings.research.member_recommendations_enabled
    ):
        candidate = lock_active_member_actor(session, authenticated)
        if personal_settings(session, candidate, settings.research):
            actor_id = candidate
    result = recommend_recipe_versions(session, actor_id, limit)
    adaptation_sources = get_public_recipe_adaptation_sources(
        session,
        [item.recipe for item in result.items],
    )
    recommendations_response = RecipeRecommendationsResponse(
        strategy=BASELINE_STRATEGY,
        personalized=result.personalized,
        weights=RecommendationWeightsResponse(
            quality=QUALITY_WEIGHT,
            saves=SAVE_POPULARITY_WEIGHT,
            forks=FORK_POPULARITY_WEIGHT,
            views=VIEW_POPULARITY_WEIGHT,
            personalized_global=PERSONALIZED_GLOBAL_WEIGHT,
            personalized_similarity=INGREDIENT_SIMILARITY_WEIGHT,
            quality_prior_mean=RATING_PRIOR_MEAN,
            quality_prior_strength=int(RATING_PRIOR_STRENGTH),
        ),
        items=[
            RecipeRecommendationResponse(
                recipe=recipe_summary_response(
                    item.recipe,
                    adaptation_source=adaptation_sources.get(item.recipe.id),
                ),
                score=item.score,
                components=RecommendationScoreBreakdown(
                    quality=item.quality,
                    save_popularity=item.save_popularity,
                    fork_popularity=item.fork_popularity,
                    view_popularity=item.view_popularity,
                    global_score=item.global_score,
                    ingredient_similarity=item.ingredient_similarity,
                ),
                reason=item.reason,
            )
            for item in result.items
        ],
    )
    session.commit()
    return recommendations_response


@router.get(
    "/my/recommendations",
    response_model=MemberRecommendationsResponse,
    responses={
        **RECOMMENDATION_ERROR_RESPONSES,
        401: {"model": ErrorResponse, "description": "A valid member session is required."},
        403: {"model": ErrorResponse, "description": "Account setup is incomplete."},
    },
    summary="Get up to four evidence-backed cards for the signed-in member",
)
def my_recommendations(
    response: Response,
    session: SessionDependency,
    authenticated: RequiredAuthenticatedSessionDependency,
    settings: SettingsDependency,
    limit: Annotated[
        int, Query(ge=1, le=MEMBER_RECOMMENDATION_LIMIT)
    ] = MEMBER_RECOMMENDATION_LIMIT,
) -> MemberRecommendationsResponse:
    apply_private_no_store(response)
    actor_id = lock_active_member_actor(session, authenticated)
    member = personal_settings(session, actor_id, settings.research)
    if member is None:
        session.commit()
        return MemberRecommendationsResponse(
            version=1, mode="disabled", strategy=BASELINE_STRATEGY, items=[], receipt=None
        )

    result = member_shelf(
        session, actor_id, limit, settings.research.member_recommendation_strategy
    )
    versions = [item.recipe for item in result.items]
    ids = [version.id for version in versions]
    engagement = get_recipe_card_engagement_aggregates(session, ids)
    adaptation_sources = get_public_recipe_adaptation_sources(session, versions)
    # Card hydration can span a publication or withdrawal. Keep only exact survivors.
    eligible = current_public_recommendation_ids(session, tuple(ids))
    items = [
        MemberRecommendationItem(
            recipe=recipe_card_response(
                item.recipe,
                card_type=RecipeCardSummary,
                engagement=engagement[item.recipe.id],
                adaptation_source=adaptation_sources.get(item.recipe.id),
            ),
            reason_code=item.reason_code,
        )
        for item in result.items
        if item.recipe.id in eligible
    ]
    receipt = issue_receipt(
        member, settings.research, result.strategy, tuple(item.recipe.id for item in items)
    )
    session.commit()
    return MemberRecommendationsResponse(
        version=1,
        receipt=receipt,
        mode="for_you" if items else "featured",
        strategy=result.strategy,
        items=items,
    )
