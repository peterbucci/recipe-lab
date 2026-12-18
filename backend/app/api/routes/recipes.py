from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.cache import apply_private_no_store
from app.api.dependencies import (
    OptionalAuthenticatedSessionDependency,
    RequiredAuthenticatedSessionDependency,
    SessionDependency,
)
from app.api.errors import ApiError
from app.api.member_context import lock_active_member_actor, recipe_viewer_state_response
from app.homepage_content import FEATURED_RECIPE_IDS
from app.models import RecipeVersion
from app.pagination import PageParams
from app.repositories.interactions import get_recipe_viewer_states
from app.repositories.recipe_diffs import (
    get_direct_substitution_pairs,
    get_recipe_version_diff_identity,
    get_recipe_versions_for_diff,
)
from app.repositories.recipes import (
    PublicRecipeHistoryEntry,
    browse_recipe_versions,
    get_current_recipe_version,
    get_public_recipe_adaptation_sources,
    get_public_recipe_history,
    get_recipe_card_engagement_aggregates,
    get_recipe_version,
    list_public_current_recipe_versions_in_order,
)
from app.schemas.errors import ErrorResponse
from app.schemas.interactions import (
    RecipeViewerStateListResponse,
    RecipeViewerStateResponse,
)
from app.schemas.recipe_diffs import RecipeDiffResponse
from app.schemas.recipes import (
    FeaturedRecipeListResponse,
    FeaturedRecipeSummary,
    RecipeCardSummary,
    RecipeDetailResponse,
    RecipeHistoryEntry,
    RecipeHistoryResponse,
    RecipePageResponse,
    RecipeSubstitutionOptionsResponse,
)
from app.services.recipe_diffs import build_recipe_diff
from app.services.recipe_responses import (
    public_user_reference,
    recipe_card_response,
    recipe_ingredient_response,
    recipe_instruction_response,
    recipe_summary_response,
    recipe_version_reference,
)
from app.services.recipe_substitutions import public_substitution_options

router = APIRouter(prefix="/recipes")

SearchTerm = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[^\x00]*$",
    ),
]
IngredientName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=200,
        pattern=r"^[^\x00]*$",
    ),
]
RecipeCategorySlug = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]
VALIDATION_ERROR_RESPONSE: dict[int | str, dict[str, object]] = {
    422: {
        "model": ErrorResponse,
        "description": "The request contains an invalid identifier or query parameter.",
    }
}
DETAIL_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    **VALIDATION_ERROR_RESPONSE,
    404: {
        "model": ErrorResponse,
        "description": "The requested recipe does not exist or is not publicly available.",
    },
}
DIFF_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {
        "model": ErrorResponse,
        "description": (
            "The target or selected base recipe does not exist or is not publicly available."
        ),
    },
    422: {
        "model": ErrorResponse,
        "description": (
            "An identifier is invalid, an implicit parent is unavailable, or the versions "
            "belong to different lineages."
        ),
    },
}


def _detail_response(
    session: Session,
    *,
    version: RecipeVersion,
    viewer_user_id: UUID | None,
) -> RecipeDetailResponse:
    engagement = get_recipe_card_engagement_aggregates(session, [version.id])[version.id]
    adaptation_source = get_public_recipe_adaptation_sources(session, [version]).get(version.id)
    return RecipeDetailResponse(
        **recipe_summary_response(
            version,
            adaptation_source=adaptation_source,
        ).model_dump(),
        total_time_minutes=version.total_time_minutes,
        active_time_minutes=version.active_time_minutes,
        difficulty=cast(Literal["easy", "medium", "hard"] | None, version.difficulty),
        notes=version.notes,
        average_rating=(
            float(engagement.average_rating) if engagement.average_rating is not None else None
        ),
        rating_count=engagement.rating_count,
        save_count=engagement.save_count,
        viewer_state=(
            recipe_viewer_state_response(
                session,
                user_id=viewer_user_id,
                recipe_version_id=version.id,
            )
            if viewer_user_id is not None
            else None
        ),
        children=[recipe_version_reference(child) for child in version.descendants],
        ingredients=[recipe_ingredient_response(item) for item in version.ingredients],
        instructions=[recipe_instruction_response(item) for item in version.instructions],
    )


def _history_entry_response(entry: PublicRecipeHistoryEntry) -> RecipeHistoryEntry:
    return RecipeHistoryEntry(
        id=entry.recipe_version_id,
        recipe_id=entry.recipe_id,
        edition_number=entry.edition_number,
        relation_kind=entry.relation_kind,
        previous_version_id=entry.previous_recipe_version_id,
        adaptation_source_version_id=entry.adaptation_source_version_id,
        declared_change_reason=entry.declared_change_reason,
        is_current=entry.is_current,
        title=entry.title,
        published_at=entry.published_at,
        author=public_user_reference(entry.author),
    )


@router.get(
    "",
    response_model=RecipePageResponse,
    responses=VALIDATION_ERROR_RESPONSE,
    summary="Browse current recipes",
)
def browse_recipes(
    session: SessionDependency,
    page: Annotated[
        int,
        Query(ge=1, le=1_000_000, description="One-based result page, up to 1,000,000."),
    ] = 1,
    page_size: Annotated[
        int,
        Query(ge=1, le=100, description="Results per page, up to 100."),
    ] = 20,
    q: Annotated[
        SearchTerm | None,
        Query(description="Trimmed, literal case-insensitive title and description substring."),
    ] = None,
    lineage_id: Annotated[
        UUID | None,
        Query(description="Return only current recipe editions in this lineage."),
    ] = None,
    ingredient: Annotated[
        IngredientName | None,
        Query(description="Filter by an exact canonical ingredient name or alias."),
    ] = None,
    is_variant: Annotated[
        bool | None,
        Query(description="Use true for adapted recipes or false for original recipes."),
    ] = None,
    category: Annotated[
        RecipeCategorySlug | None,
        Query(description="Return only recipes with this exact curated category slug."),
    ] = None,
    sort: Annotated[
        Literal["title", "newest"],
        Query(
            description=(
                "Use title for the stable catalog order or newest for reverse publication "
                "time with a stable recipe-ID tie-break."
            )
        ),
    ] = "title",
) -> RecipePageResponse:
    pagination = PageParams(page=page, page_size=page_size)
    result = browse_recipe_versions(
        session,
        search=q,
        lineage_id=lineage_id,
        ingredient_name=ingredient,
        is_variant=is_variant,
        category_slug=category,
        sort=sort,
        offset=pagination.offset,
        limit=page_size,
    )
    engagement = get_recipe_card_engagement_aggregates(
        session,
        [item.id for item in result.items],
    )
    adaptation_sources = get_public_recipe_adaptation_sources(
        session,
        result.items,
    )
    return RecipePageResponse(
        items=[
            recipe_card_response(
                item,
                card_type=RecipeCardSummary,
                engagement=engagement[item.id],
                adaptation_source=adaptation_sources.get(item.id),
            )
            for item in result.items
        ],
        page=page,
        page_size=page_size,
        total=result.total,
        total_pages=pagination.total_pages(result.total),
    )


@router.get(
    "/featured",
    response_model=FeaturedRecipeListResponse,
    summary="List globally featured recipes",
    description=(
        "Returns one deploy-reviewed editorial selection in display order. The result is "
        "the same for every viewer, is not a recommendation, and silently omits any selected "
        "stable recipe whose current edition is not publicly readable."
    ),
)
def featured_recipes(session: SessionDependency) -> FeaturedRecipeListResponse:
    recipes = list_public_current_recipe_versions_in_order(
        session,
        FEATURED_RECIPE_IDS,
    )
    engagement = get_recipe_card_engagement_aggregates(
        session,
        [recipe.id for recipe in recipes],
    )
    adaptation_sources = get_public_recipe_adaptation_sources(
        session,
        recipes,
    )
    return FeaturedRecipeListResponse(
        items=[
            recipe_card_response(
                item,
                card_type=FeaturedRecipeSummary,
                engagement=engagement[item.id],
                adaptation_source=adaptation_sources.get(item.id),
            )
            for item in recipes
        ]
    )


@router.get(
    "/viewer-states",
    response_model=RecipeViewerStateListResponse,
    responses={
        401: {
            "model": ErrorResponse,
            "description": "A valid member session is required.",
        },
        403: {
            "model": ErrorResponse,
            "description": "Account setup is incomplete.",
        },
        **VALIDATION_ERROR_RESPONSE,
    },
    summary="Load my saved and rating state for visible recipe cards",
)
def recipe_viewer_states_for_current_user(
    response: Response,
    session: SessionDependency,
    authenticated: RequiredAuthenticatedSessionDependency,
    recipe_version_ids: Annotated[
        list[UUID],
        Query(alias="recipe_version_id", min_length=1, max_length=100),
    ],
) -> RecipeViewerStateListResponse:
    actor_id = lock_active_member_actor(session, authenticated)
    states = get_recipe_viewer_states(
        session,
        user_id=actor_id,
        recipe_version_ids=recipe_version_ids,
    )
    result = RecipeViewerStateListResponse(
        items=[
            RecipeViewerStateResponse(
                recipe_version_id=recipe_version_id,
                saved=state.saved,
                rating=state.rating,
                can_revise=state.can_revise,
            )
            for recipe_version_id, state in states.items()
        ]
    )
    session.commit()
    apply_private_no_store(response)
    return result


@router.get(
    "/current/{recipe_id}",
    response_model=RecipeDetailResponse,
    responses=DETAIL_ERROR_RESPONSES,
    summary="Read the current version of a stable recipe",
    description=(
        "Resolves one stable recipe identifier to its explicitly selected current exact "
        "version. A hidden current version returns not found; older readable editions are "
        "never used as a fallback."
    ),
)
def current_recipe_detail(
    recipe_id: UUID,
    response: Response,
    session: SessionDependency,
    authenticated: OptionalAuthenticatedSessionDependency,
) -> RecipeDetailResponse:
    apply_private_no_store(response)
    version = get_current_recipe_version(session, recipe_id)
    if version is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or its current version is not publicly available.",
        )

    detail = _detail_response(
        session,
        version=version,
        viewer_user_id=authenticated.user_id if authenticated is not None else None,
    )
    session.commit()
    return detail


@router.get(
    "/{recipe_version_id}/history",
    response_model=RecipeHistoryResponse,
    responses=DETAIL_ERROR_RESPONSES,
    summary="Read a stable recipe's public edition history",
    description=(
        "Resolves one readable exact version to its stable recipe, then returns bounded "
        "readable same-recipe editions and readable current adaptations whose first edition "
        "was adapted from any exact edition of that recipe. Hidden versions are omitted as "
        "descriptive entries; exact predecessor and source identifiers remain topology, and "
        "a hidden current version never falls back to an older edition."
    ),
)
def recipe_history(
    recipe_version_id: UUID,
    session: SessionDependency,
) -> RecipeHistoryResponse:
    history = get_public_recipe_history(session, recipe_version_id)
    if history is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )
    return RecipeHistoryResponse(
        recipe_id=history.recipe_id,
        selected_version_id=history.selected_recipe_version_id,
        current_version_id=history.current_recipe_version_id,
        editions=[_history_entry_response(item) for item in history.editions],
        adaptations=[_history_entry_response(item) for item in history.adaptations],
        editions_truncated=history.editions_truncated,
        adaptations_truncated=history.adaptations_truncated,
    )


@router.get(
    "/{recipe_version_id}",
    response_model=RecipeDetailResponse,
    responses=DETAIL_ERROR_RESPONSES,
    summary="Read a structured recipe version",
)
def recipe_detail(
    recipe_version_id: UUID,
    response: Response,
    session: SessionDependency,
    authenticated: OptionalAuthenticatedSessionDependency,
) -> RecipeDetailResponse:
    apply_private_no_store(response)
    version = get_recipe_version(session, recipe_version_id)
    if version is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )

    detail = _detail_response(
        session,
        version=version,
        viewer_user_id=authenticated.user_id if authenticated is not None else None,
    )
    session.commit()
    return detail


@router.get(
    "/{recipe_version_id}/substitutions",
    response_model=RecipeSubstitutionOptionsResponse,
    responses=DETAIL_ERROR_RESPONSES,
    summary="Explore published recipe changes and manual guidance",
    description=(
        "Returns read-only examples for an exact public version. An empty list means "
        "no reviewed example is available. No session or draft is required."
    ),
)
def recipe_substitutions(
    recipe_version_id: UUID,
    response: Response,
    session: SessionDependency,
) -> RecipeSubstitutionOptionsResponse:
    apply_private_no_store(response)
    options = public_substitution_options(session, recipe_version_id)
    if options is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )
    return RecipeSubstitutionOptionsResponse(recipe_version_id=recipe_version_id, options=options)


@router.get(
    "/{recipe_version_id}/diff",
    response_model=RecipeDiffResponse,
    responses=DIFF_ERROR_RESPONSES,
    summary="Compare structured recipe versions",
    description=(
        "Compares a base snapshot with the target recipe version. When base_version_id is "
        "omitted, a revision uses its previous same-recipe edition and an adaptation uses "
        "its exact cross-recipe source. Explicit comparisons may select any version in the "
        "same lineage."
    ),
)
def recipe_diff(
    recipe_version_id: UUID,
    session: SessionDependency,
    base_version_id: Annotated[
        UUID | None,
        Query(
            description=(
                "Version to compare from. Omit this value to use the target's topology-aware "
                "default base."
            )
        ),
    ] = None,
) -> RecipeDiffResponse:
    target_identity = get_recipe_version_diff_identity(session, recipe_version_id)
    if target_identity is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )

    resolved_base_id = base_version_id or target_identity.default_base_version_id
    if resolved_base_id is None:
        raise ApiError(
            status_code=422,
            code="recipe_has_no_parent",
            message=f"Recipe version {recipe_version_id} has no parent to compare.",
        )

    versions = get_recipe_versions_for_diff(
        session,
        {resolved_base_id, recipe_version_id},
    )
    target = versions.get(recipe_version_id)
    if target is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )

    base = versions.get(resolved_base_id)
    if base is None:
        raise ApiError(
            status_code=404,
            code="recipe_not_found",
            message="The recipe was not found or is not publicly available.",
        )

    if base.lineage_id != target.lineage_id:
        raise ApiError(
            status_code=422,
            code="recipe_lineage_mismatch",
            message=(
                f"Recipe versions {resolved_base_id} and {recipe_version_id} do not belong "
                "to the same lineage."
            ),
        )

    ingredient_ids = {
        item.ingredient_id for version in (base, target) for item in version.ingredients
    }
    substitution_pairs = get_direct_substitution_pairs(session, ingredient_ids)
    return build_recipe_diff(
        base=base,
        target=target,
        substitution_pairs=substitution_pairs,
    )
