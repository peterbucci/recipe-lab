from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NamedTuple, cast
from uuid import UUID

from sqlalchemy import ARRAY, Numeric, Uuid, any_, case, distinct, exists, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.orm import Session, load_only

from app.core.config import settings
from app.models import (
    IngredientCatalogName,
    PreferenceEvent,
    RecipeEdition,
    RecipeIngredient,
    RecipeRating,
    RecipeSave,
    RecipeVersion,
    RecommendationDismissal,
)
from app.policies.recipe_visibility import publicly_readable_recipe_version_filter
from app.repositories.recipes import current_recipe_version_filter, recipe_card_load_options
from app.services.recommendation_scoring import (
    MAX_RECOMMENDATIONS,
    BaselineNormalization,
    BaselineSource,
    QualitativeIngredientMeasure,
    RecommendationIngredientMeasure,
)

RECOMMENDATION_SHORTLIST_POLICY = "baseline-v1-shortlist-v1"
MAX_RECOMMENDATION_CANDIDATES = settings.research.recommendation_max_candidates
MAX_RECOMMENDATION_PROFILE_RECORDS = settings.research.recommendation_max_profile_records
_PERSONALIZED_LANE_DIVISOR = 2
_ZERO = Decimal(0)
# Only canonical catalog entries affect the explanation filter. The baseline
# similarity calculation still compares every ingredient by ID.
STAPLE_NAMES = frozenset(
    {
        "water",
        "salt",
        "table salt",
        "sea salt",
        "kosher salt",
        "black pepper",
        "pepper",
        "oil",
        "olive oil",
        "neutral oil",
        "vegetable oil",
    }
)


class _MeasureRow(NamedTuple):
    id: UUID
    ingredient_id: UUID
    measure_mode: str
    quantity_min: Decimal | None
    quantity_max: Decimal | None
    measurement_unit_id: UUID | None
    package_size_id: UUID | None


def recommendation_ingredient_measure(
    item: RecipeIngredient | _MeasureRow,
) -> RecommendationIngredientMeasure:
    """Adapt one validated storage row without using its display label."""

    if item.measure_mode == "exact":
        return RecommendationIngredientMeasure(
            ingredient_id=item.ingredient_id,
            kind="exact",
            value=item.quantity_min,
            unit_id=item.measurement_unit_id,
            package_size_id=item.package_size_id,
        )
    if item.measure_mode == "range":
        return RecommendationIngredientMeasure(
            ingredient_id=item.ingredient_id,
            kind="range",
            minimum=item.quantity_min,
            maximum=item.quantity_max,
            unit_id=item.measurement_unit_id,
            package_size_id=item.package_size_id,
        )
    if item.measure_mode in {"to_taste", "as_needed", "unspecified"}:
        return RecommendationIngredientMeasure(
            ingredient_id=item.ingredient_id,
            kind="qualitative",
            qualitative_value=cast(QualitativeIngredientMeasure, item.measure_mode),
        )
    raise RuntimeError(f"Recipe ingredient {item.id} has an unsupported measure mode.")


@dataclass(frozen=True, slots=True)
class RecommendationCandidateData:
    recipe: RecipeVersion
    ingredient_measures: tuple[RecommendationIngredientMeasure, ...]
    rating_sum: int
    rating_count: int
    save_count: int
    fork_count: int
    view_count: int

    @property
    def ingredient_ids(self) -> frozenset[UUID]:
        return frozenset(measure.ingredient_id for measure in self.ingredient_measures)


@dataclass(frozen=True, slots=True)
class RecommendationUserRating:
    recipe_version_id: UUID
    rating: int


@dataclass(frozen=True, slots=True)
class RecommendationUserEvent:
    recipe_version_id: UUID
    event_type: str
    related_recipe_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class RecommendationData:
    candidates: tuple[RecommendationCandidateData, ...]
    historical_sources: tuple[BaselineSource, ...]
    staple_ingredient_ids: frozenset[UUID]
    saved_recipe_version_ids: frozenset[UUID]
    ratings: tuple[RecommendationUserRating, ...]
    events: tuple[RecommendationUserEvent, ...]
    normalization: BaselineNormalization


@dataclass(frozen=True, slots=True)
class _ProfileData:
    saved_recipe_version_ids: tuple[UUID, ...] = ()
    ratings: tuple[RecommendationUserRating, ...] = ()
    events: tuple[RecommendationUserEvent, ...] = ()


def _aggregate_subqueries() -> tuple[Any, Any, Any]:
    rating_aggregates = (
        select(
            RecipeRating.recipe_version_id.label("recipe_version_id"),
            func.sum(RecipeRating.rating).label("rating_sum"),
            func.count(RecipeRating.user_id).label("rating_count"),
        )
        .group_by(RecipeRating.recipe_version_id)
        .subquery()
    )
    save_aggregates = (
        select(
            RecipeSave.recipe_version_id.label("recipe_version_id"),
            func.count(distinct(RecipeSave.user_id)).label("save_count"),
        )
        .group_by(RecipeSave.recipe_version_id)
        .subquery()
    )
    event_aggregates = (
        select(
            PreferenceEvent.recipe_version_id.label("recipe_version_id"),
            func.count(distinct(PreferenceEvent.user_id))
            .filter(PreferenceEvent.event_type == "fork")
            .label("fork_count"),
            func.count(distinct(PreferenceEvent.user_id))
            .filter(PreferenceEvent.event_type == "view")
            .label("view_count"),
        )
        .where(PreferenceEvent.event_type.in_(("fork", "view")))
        .group_by(PreferenceEvent.recipe_version_id)
        .subquery()
    )
    return rating_aggregates, save_aggregates, event_aggregates


def _member_has_not_interacted(user_id: UUID) -> tuple[Any, ...]:
    saved = exists().where(
        RecipeSave.user_id == user_id,
        RecipeSave.recipe_version_id == RecipeVersion.id,
    )
    rated = exists().where(
        RecipeRating.user_id == user_id,
        RecipeRating.recipe_version_id == RecipeVersion.id,
    )
    direct_event = exists().where(
        PreferenceEvent.user_id == user_id,
        PreferenceEvent.recipe_version_id == RecipeVersion.id,
    )
    related_event = exists().where(
        PreferenceEvent.user_id == user_id,
        PreferenceEvent.related_recipe_version_id == RecipeVersion.id,
    )
    # Dismissing a recipe covers future editions, but not another cook's adaptations.
    dismissed = exists().where(
        RecommendationDismissal.user_id == user_id,
        RecommendationDismissal.restored_at.is_(None),
        RecommendationDismissal.recipe_id == RecipeEdition.recipe_id,
        RecipeEdition.recipe_version_id == RecipeVersion.id,
    )
    return (~saved, ~rated, ~direct_event, ~related_event, ~dismissed)


def _eligible_candidate_pool(user_id: UUID | None) -> Any:
    rating_aggregates, save_aggregates, event_aggregates = _aggregate_subqueries()
    rating_sum = func.coalesce(rating_aggregates.c.rating_sum, 0)
    rating_count = func.coalesce(rating_aggregates.c.rating_count, 0)
    save_count = func.coalesce(save_aggregates.c.save_count, 0)
    fork_count = func.coalesce(event_aggregates.c.fork_count, 0)
    view_count = func.coalesce(event_aggregates.c.view_count, 0)
    maximum_save_count = func.max(save_count).over()
    maximum_fork_count = func.max(fork_count).over()
    maximum_view_count = func.max(view_count).over()

    quality = (
        (sql_cast(rating_sum + 15, Numeric(24, 12)) / (rating_count + 5)) - Decimal(1)
    ) / Decimal(4)
    normalized_saves = func.coalesce(
        sql_cast(save_count, Numeric(24, 12)) / func.nullif(maximum_save_count, 0),
        _ZERO,
    )
    normalized_forks = func.coalesce(
        sql_cast(fork_count, Numeric(24, 12)) / func.nullif(maximum_fork_count, 0),
        _ZERO,
    )
    normalized_views = func.coalesce(
        sql_cast(view_count, Numeric(24, 12)) / func.nullif(maximum_view_count, 0),
        _ZERO,
    )
    global_score = (
        Decimal("0.55") * quality
        + Decimal("0.20") * normalized_saves
        + Decimal("0.15") * normalized_forks
        + Decimal("0.10") * normalized_views
    )

    filters: list[Any] = [
        publicly_readable_recipe_version_filter(),
        current_recipe_version_filter(),
    ]
    if user_id is not None:
        filters.extend(_member_has_not_interacted(user_id))
    return (
        select(
            RecipeVersion.id.label("recipe_version_id"),
            RecipeVersion.title.label("title"),
            RecipeVersion.version_number.label("version_number"),
            rating_sum.label("rating_sum"),
            rating_count.label("rating_count"),
            save_count.label("save_count"),
            fork_count.label("fork_count"),
            view_count.label("view_count"),
            maximum_save_count.label("maximum_save_count"),
            maximum_fork_count.label("maximum_fork_count"),
            maximum_view_count.label("maximum_view_count"),
            func.round(global_score, 6).label("global_score"),
        )
        .outerjoin(
            rating_aggregates,
            rating_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .outerjoin(
            save_aggregates,
            save_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .outerjoin(
            event_aggregates,
            event_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .where(*filters)
        .cte("eligible_recommendation_candidates")
    )


def _global_shortlist_statement(eligible: Any, capacity: int) -> Any:
    return (
        select(
            eligible.c.recipe_version_id,
            eligible.c.maximum_save_count,
            eligible.c.maximum_fork_count,
            eligible.c.maximum_view_count,
        )
        .order_by(
            eligible.c.global_score.desc(),
            func.lower(func.btrim(eligible.c.title)),
            func.btrim(eligible.c.title),
            eligible.c.version_number,
            eligible.c.recipe_version_id,
        )
        .limit(capacity)
    )


def _personalized_shortlist_statement(
    eligible: Any,
    source_recipe_version_ids: tuple[UUID, ...],
    capacity: int,
) -> Any:
    anchor_ingredients = (
        select(distinct(RecipeIngredient.ingredient_id).label("ingredient_id"))
        .join(
            RecipeVersion,
            RecipeVersion.id == RecipeIngredient.recipe_version_id,
        )
        .where(
            RecipeIngredient.recipe_version_id
            == any_(sql_cast(list(source_recipe_version_ids), ARRAY(Uuid))),
            publicly_readable_recipe_version_filter(),
        )
        .subquery()
    )
    overlap = (
        select(
            RecipeIngredient.recipe_version_id.label("recipe_version_id"),
            func.count(distinct(RecipeIngredient.ingredient_id)).label("overlap_count"),
        )
        .where(RecipeIngredient.ingredient_id.in_(select(anchor_ingredients.c.ingredient_id)))
        .group_by(RecipeIngredient.recipe_version_id)
        .subquery()
    )
    return (
        select(eligible.c.recipe_version_id)
        .join(overlap, overlap.c.recipe_version_id == eligible.c.recipe_version_id)
        .where(overlap.c.overlap_count > 0)
        .order_by(
            overlap.c.overlap_count.desc(),
            eligible.c.global_score.desc(),
            func.lower(func.btrim(eligible.c.title)),
            func.btrim(eligible.c.title),
            eligible.c.version_number,
            eligible.c.recipe_version_id,
        )
        .limit(capacity)
    )


def _load_profile_data(session: Session, user_id: UUID, capacity: int) -> _ProfileData:
    """Prefer current strong signals, then recent distinct fork/view signals."""

    if capacity <= 0:
        return _ProfileData()
    saved_rows = tuple(
        session.scalars(
            select(RecipeSave.recipe_version_id)
            .where(RecipeSave.user_id == user_id)
            .order_by(RecipeSave.created_at.desc(), RecipeSave.recipe_version_id)
            .limit(capacity)
        )
    )
    remaining = capacity - len(saved_rows)
    rating_rows: tuple[Any, ...] = ()
    if remaining > 0:
        rating_rows = tuple(
            session.execute(
                select(RecipeRating.recipe_version_id, RecipeRating.rating)
                .where(
                    RecipeRating.user_id == user_id,
                    RecipeRating.rating >= 4,
                )
                .order_by(
                    RecipeRating.rating.desc(),
                    RecipeRating.created_at.desc(),
                    RecipeRating.recipe_version_id,
                )
                .limit(remaining)
            )
        )
    ratings = tuple(
        RecommendationUserRating(recipe_version_id=recipe_version_id, rating=int(rating))
        for recipe_version_id, rating in rating_rows
    )
    remaining -= len(ratings)
    event_rows: tuple[Any, ...] = ()
    if remaining > 0:
        latest_event_at = func.max(PreferenceEvent.occurred_at)
        event_rows = tuple(
            session.execute(
                select(
                    PreferenceEvent.recipe_version_id,
                    PreferenceEvent.event_type,
                    PreferenceEvent.related_recipe_version_id,
                )
                .where(
                    PreferenceEvent.user_id == user_id,
                    PreferenceEvent.event_type.in_(("fork", "view")),
                )
                .group_by(
                    PreferenceEvent.recipe_version_id,
                    PreferenceEvent.event_type,
                    PreferenceEvent.related_recipe_version_id,
                )
                .order_by(
                    case((PreferenceEvent.event_type == "fork", 0), else_=1),
                    latest_event_at.desc(),
                    PreferenceEvent.recipe_version_id,
                    PreferenceEvent.related_recipe_version_id.nulls_last(),
                )
                .limit(remaining)
            )
        )
    events = tuple(
        RecommendationUserEvent(
            recipe_version_id=recipe_version_id,
            event_type=event_type,
            related_recipe_version_id=related_recipe_version_id,
        )
        for recipe_version_id, event_type, related_recipe_version_id in event_rows
    )
    return _ProfileData(
        saved_recipe_version_ids=saved_rows,
        ratings=ratings,
        events=events,
    )


def _positive_source_ids(profile: _ProfileData, capacity: int) -> tuple[UUID, ...]:
    ordered: list[UUID] = []
    seen: set[UUID] = set()

    def include(recipe_version_id: UUID | None) -> None:
        if recipe_version_id is None or recipe_version_id in seen or len(ordered) >= capacity:
            return
        seen.add(recipe_version_id)
        ordered.append(recipe_version_id)

    for recipe_version_id in profile.saved_recipe_version_ids:
        include(recipe_version_id)
    for rating in profile.ratings:
        include(rating.recipe_version_id)
    for event in profile.events:
        include(event.recipe_version_id)
        if event.event_type == "fork":
            include(event.related_recipe_version_id)
    return tuple(ordered)


def _load_shortlist(
    session: Session,
    *,
    user_id: UUID | None,
    source_recipe_version_ids: tuple[UUID, ...],
    capacity: int,
) -> tuple[tuple[UUID, ...], BaselineNormalization]:
    if capacity <= 0:
        return (), BaselineNormalization()
    eligible = _eligible_candidate_pool(user_id)
    global_rows = tuple(session.execute(_global_shortlist_statement(eligible, capacity)))
    normalization = (
        BaselineNormalization(
            maximum_save_count=int(global_rows[0][1]),
            maximum_fork_count=int(global_rows[0][2]),
            maximum_view_count=int(global_rows[0][3]),
        )
        if global_rows
        else BaselineNormalization()
    )
    global_ids = tuple(cast(UUID, row[0]) for row in global_rows)
    # A short page already contains every eligible ID. In that case an
    # overlap query cannot add a candidate, and scoring defines the final order.
    if len(global_ids) < capacity:
        return global_ids, normalization
    personalized_ids: tuple[UUID, ...] = ()
    if source_recipe_version_ids:
        personalized_capacity = capacity // _PERSONALIZED_LANE_DIVISOR
        if personalized_capacity > 0:
            personalized_ids = tuple(
                session.scalars(
                    _personalized_shortlist_statement(
                        eligible,
                        source_recipe_version_ids,
                        personalized_capacity,
                    )
                )
            )

    shortlist: list[UUID] = []
    seen: set[UUID] = set()
    for recipe_version_id in (*personalized_ids, *global_ids):
        if recipe_version_id in seen:
            continue
        seen.add(recipe_version_id)
        shortlist.append(recipe_version_id)
        if len(shortlist) == capacity:
            break
    return tuple(shortlist), normalization


def load_recommendation_shortlist(
    session: Session,
    user_id: UUID | None,
    positive_source_ids: tuple[UUID, ...],
    history_size: int,
) -> tuple[tuple[UUID, ...], BaselineNormalization]:
    """Share eligibility and the total version budget across both strategies."""

    return _load_shortlist(
        session,
        user_id=user_id,
        source_recipe_version_ids=positive_source_ids,
        capacity=MAX_RECOMMENDATION_CANDIDATES - history_size,
    )


def _load_candidate_details(
    session: Session,
    recipe_version_ids: tuple[UUID, ...],
) -> tuple[RecommendationCandidateData, ...]:
    if not recipe_version_ids:
        return ()
    rating_aggregates, save_aggregates, event_aggregates = _aggregate_subqueries()
    statement = (
        select(
            RecipeVersion,
            func.coalesce(rating_aggregates.c.rating_sum, 0),
            func.coalesce(rating_aggregates.c.rating_count, 0),
            func.coalesce(save_aggregates.c.save_count, 0),
            func.coalesce(event_aggregates.c.fork_count, 0),
            func.coalesce(event_aggregates.c.view_count, 0),
        )
        .outerjoin(
            rating_aggregates,
            rating_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .outerjoin(
            save_aggregates,
            save_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .outerjoin(
            event_aggregates,
            event_aggregates.c.recipe_version_id == RecipeVersion.id,
        )
        .where(
            RecipeVersion.id == any_(sql_cast(list(recipe_version_ids), ARRAY(Uuid))),
            publicly_readable_recipe_version_filter(),
            current_recipe_version_filter(),
        )
        .options(load_only(RecipeVersion.id, RecipeVersion.title, RecipeVersion.version_number))
        .order_by(
            func.lower(func.btrim(RecipeVersion.title)),
            func.btrim(RecipeVersion.title),
            RecipeVersion.version_number,
            RecipeVersion.id,
        )
    )
    rows = tuple(session.execute(statement))
    if not rows:
        return ()
    measures = load_recommendation_measures(session, tuple(row[0].id for row in rows))
    return tuple(
        RecommendationCandidateData(
            recipe=recipe,
            ingredient_measures=tuple(measures[recipe.id]),
            rating_sum=int(rating_sum),
            rating_count=int(rating_count),
            save_count=int(save_count),
            fork_count=int(fork_count),
            view_count=int(view_count),
        )
        for recipe, rating_sum, rating_count, save_count, fork_count, view_count in rows
    )


def load_recommendation_measures(
    session: Session, recipe_version_ids: tuple[UUID, ...]
) -> dict[UUID, list[RecommendationIngredientMeasure]]:
    # Preserve every structured occurrence in display order without building
    # ORM ingredient objects or loading card relationships for the whole shortlist.
    measures: dict[UUID, list[RecommendationIngredientMeasure]] = {
        version_id: [] for version_id in recipe_version_ids
    }
    occurrences = (
        select(
            RecipeIngredient.recipe_version_id,
            RecipeIngredient.id,
            RecipeIngredient.ingredient_id,
            RecipeIngredient.measure_mode,
            RecipeIngredient.quantity_min,
            RecipeIngredient.quantity_max,
            RecipeIngredient.measurement_unit_id,
            RecipeIngredient.package_size_id,
        )
        .where(RecipeIngredient.recipe_version_id == any_(sql_cast(list(measures), ARRAY(Uuid))))
        .order_by(RecipeIngredient.recipe_version_id, RecipeIngredient.display_order)
    )
    for version_id, *values in session.execute(occurrences):
        measures[version_id].append(recommendation_ingredient_measure(_MeasureRow(*values)))
    return measures


def _load_historical_sources(
    session: Session, recipe_version_ids: tuple[UUID, ...]
) -> tuple[tuple[BaselineSource, ...], frozenset[UUID]]:
    """Load only the ingredient sets for readable history, without card or popularity data."""

    if not recipe_version_ids:
        return (), frozenset()
    # Return at most one row per exact source, even for long ingredient lists.
    ids = RecipeIngredient.ingredient_id
    statement = (
        select(
            RecipeVersion.id,
            func.array_agg(ids).filter(ids.is_not(None)),
            func.array_agg(ids).filter(IngredientCatalogName.normalized_name.in_(STAPLE_NAMES)),
        )
        .outerjoin(RecipeIngredient, RecipeIngredient.recipe_version_id == RecipeVersion.id)
        .outerjoin(IngredientCatalogName, IngredientCatalogName.canonical_ingredient_id == ids)
        .where(
            RecipeVersion.id == any_(sql_cast(list(recipe_version_ids), ARRAY(Uuid))),
            publicly_readable_recipe_version_filter(),
        )
        .group_by(RecipeVersion.id)
    )
    ingredients: dict[UUID, frozenset[UUID]] = {}
    staples: set[UUID] = set()
    for version_id, ingredient_ids, staple_ids in session.execute(statement):
        ingredients[version_id] = frozenset(ingredient_ids or ())
        staples.update(staple_ids or ())
    sources = tuple(
        BaselineSource(version_id, ingredients[version_id])
        for version_id in recipe_version_ids
        if version_id in ingredients
    )
    return sources, frozenset(staples)


def current_public_recommendation_cards(
    session: Session, recipe_version_ids: tuple[UUID, ...]
) -> dict[UUID, RecipeVersion]:
    """Hydrate only the ranked winners and recheck their exact current identity in bulk."""

    if not recipe_version_ids:
        return {}
    statement = (
        select(RecipeVersion)
        .where(
            RecipeVersion.id.in_(recipe_version_ids),
            publicly_readable_recipe_version_filter(),
            current_recipe_version_filter(),
        )
        .options(*recipe_card_load_options())
    )
    return {recipe.id: recipe for recipe in session.scalars(statement)}


def current_public_recommendation_ids(
    session: Session, recipe_version_ids: tuple[UUID, ...]
) -> frozenset[UUID]:
    """Recheck exact ranked editions together, never substituting a newer or older one."""

    if not recipe_version_ids:
        return frozenset()
    return frozenset(
        session.scalars(
            select(RecipeVersion.id).where(
                RecipeVersion.id.in_(recipe_version_ids),
                publicly_readable_recipe_version_filter(),
                current_recipe_version_filter(),
            )
        )
    )


def load_recommendation_data(
    session: Session,
    user_id: UUID | None,
) -> RecommendationData:
    """Load a deterministic bounded shortlist and the active member's strongest history."""

    source_capacity = max(0, MAX_RECOMMENDATION_CANDIDATES - MAX_RECOMMENDATIONS)
    profile = (
        _load_profile_data(
            session,
            user_id,
            min(MAX_RECOMMENDATION_PROFILE_RECORDS, source_capacity),
        )
        if user_id is not None
        else _ProfileData()
    )
    source_recipe_version_ids = _positive_source_ids(profile, source_capacity)
    shortlist_ids, normalization = load_recommendation_shortlist(
        session,
        user_id,
        positive_source_ids=source_recipe_version_ids,
        history_size=len(source_recipe_version_ids),
    )
    current_candidates = _load_candidate_details(session, shortlist_ids)
    historical_sources, staples = _load_historical_sources(session, source_recipe_version_ids)
    return RecommendationData(
        candidates=current_candidates,
        historical_sources=historical_sources,
        staple_ingredient_ids=staples,
        saved_recipe_version_ids=frozenset(profile.saved_recipe_version_ids),
        ratings=profile.ratings,
        events=profile.events,
        normalization=normalization,
    )
