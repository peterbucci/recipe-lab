"""Bounded, member-specific input for the local content strategy."""

from dataclasses import dataclass
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import ARRAY, Uuid, any_, case, func, literal, null, select, union_all
from sqlalchemy import cast as sql_cast
from sqlalchemy.orm import Session

from app.models import (
    IngredientCatalogName,
    PreferenceEvent,
    RecipeEdition,
    RecipeInstructionAction,
    RecipeRating,
    RecipeSave,
    RecipeVersion,
    RecipeVersionCategory,
)
from app.policies.recipe_visibility import publicly_readable_recipe_version_filter
from app.repositories import recommendations
from app.repositories.recipes import current_recipe_version_filter
from app.services.content_scoring import (
    HISTORY_LIMIT,
    ContentPolicy,
    ContentRecipe,
    ContentSignal,
    signal_weight,
)
from app.services.recommendation_scoring import MAX_RECOMMENDATIONS


@dataclass(frozen=True, slots=True)
class ContentData:
    candidates: tuple[ContentRecipe, ...]
    history: tuple[ContentSignal, ...]
    staple_ingredient_ids: frozenset[UUID]


class _HistoryRow(NamedTuple):
    version_id: UUID
    saved: bool | None
    rating: int | None
    viewed: bool
    adaptations: int


def _history_rows(session: Session, user_id: UUID, capacity: int) -> tuple[_HistoryRow, ...]:
    if capacity <= 0:
        return ()

    # One immutable fork event per child. A revision is never an adaptation.
    # Require both endpoints to be readable before crediting either one.
    readable = select(RecipeVersion.id).where(publicly_readable_recipe_version_filter())
    forks = (
        select(
            PreferenceEvent.recipe_version_id.label("source"),
            PreferenceEvent.related_recipe_version_id.label("child"),
            PreferenceEvent.occurred_at,
        )
        .join(RecipeVersion, RecipeVersion.id == PreferenceEvent.related_recipe_version_id)
        .join(RecipeEdition, RecipeEdition.recipe_version_id == RecipeVersion.id)
        .where(
            PreferenceEvent.user_id == user_id,
            PreferenceEvent.event_type == "fork",
            RecipeEdition.relation_kind == "adaptation",
            RecipeVersion.parent_version_id == PreferenceEvent.recipe_version_id,
            publicly_readable_recipe_version_filter(),
            PreferenceEvent.recipe_version_id.in_(readable),
        )
        .cte("readable_adaptations")
    )
    # Only live rows establish active saves and ratings. Old events still affect
    # recency and an explicit unsave is distinguishable from no save history.
    activity = union_all(
        select(
            RecipeRating.recipe_version_id.label("version_id"),
            RecipeRating.created_at.label("at"),
            literal("rating").label("kind"),
            RecipeRating.rating,
        ).where(RecipeRating.user_id == user_id),
        select(RecipeSave.recipe_version_id, RecipeSave.created_at, literal("save"), null()).where(
            RecipeSave.user_id == user_id
        ),
        select(
            PreferenceEvent.recipe_version_id,
            PreferenceEvent.occurred_at,
            case(
                (PreferenceEvent.event_type == "view", "view"),
                (PreferenceEvent.saved_value.is_(False), "unsave"),
                else_="activity",
            ),
            null(),
        ).where(PreferenceEvent.user_id == user_id, PreferenceEvent.event_type != "fork"),
        select(forks.c.source, forks.c.occurred_at, literal("fork"), null()),
        select(forks.c.child, forks.c.occurred_at, literal("fork"), null()),
    ).subquery()
    has_save = func.bool_or(activity.c.kind == "save")
    unsaved = func.bool_or(activity.c.kind == "unsave")
    rating = func.max(activity.c.rating)
    adaptations = func.count().filter(activity.c.kind == "fork")
    priority = case(
        (has_save | rating.is_not(None), 0),
        (unsaved | (adaptations > 0), 1),
        else_=2,
    )
    statement = (
        select(
            activity.c.version_id,
            case((has_save, True), (unsaved, False)),
            rating,
            func.bool_or(activity.c.kind == "view"),
            adaptations,
        )
        .where(activity.c.version_id.in_(readable))
        .group_by(activity.c.version_id)
        .having(func.bool_or(activity.c.kind != "activity"))
        .order_by(priority, func.max(activity.c.at).desc(), activity.c.version_id)
        .limit(capacity)
    )
    return tuple(_HistoryRow(*row) for row in session.execute(statement))


def _load_features(
    session: Session, version_ids: tuple[UUID, ...], *, current_only: bool
) -> dict[UUID, ContentRecipe]:
    if not version_ids:
        return {}

    # Aggregate each relation once for this batch. Joining individual actions
    # and categories would multiply the ingredient occurrences.
    versions = any_(sql_cast(list(version_ids), ARRAY(Uuid)))
    categories = (
        select(
            RecipeVersionCategory.recipe_version_id,
            func.array_agg(RecipeVersionCategory.recipe_category_id).label("ids"),
        )
        .where(RecipeVersionCategory.recipe_version_id == versions)
        .group_by(RecipeVersionCategory.recipe_version_id)
        .subquery()
    )
    actions = (
        select(
            RecipeInstructionAction.recipe_version_id,
            func.array_agg(RecipeInstructionAction.action_type_id.distinct()).label("ids"),
        )
        .where(RecipeInstructionAction.recipe_version_id == versions)
        .group_by(RecipeInstructionAction.recipe_version_id)
        .subquery()
    )
    statement = (
        select(
            RecipeVersion.id,
            RecipeEdition.recipe_id,
            RecipeEdition.lineage_id,
            RecipeVersion.title,
            categories.c.ids,
            actions.c.ids,
            RecipeVersion.servings,
            func.coalesce(
                RecipeEdition.previous_recipe_version_id, RecipeVersion.parent_version_id
            ),
        )
        .join(RecipeEdition, RecipeEdition.recipe_version_id == RecipeVersion.id)
        .outerjoin(categories, categories.c.recipe_version_id == RecipeVersion.id)
        .outerjoin(actions, actions.c.recipe_version_id == RecipeVersion.id)
        .where(RecipeVersion.id == versions, publicly_readable_recipe_version_filter())
    )
    if current_only:
        statement = statement.where(current_recipe_version_filter())
    rows = session.execute(statement).all()
    if not rows:
        return {}
    measures = recommendations.load_recommendation_measures(session, tuple(row[0] for row in rows))
    return {
        version: ContentRecipe(
            recipe_version_id=version,
            recipe_id=recipe,
            lineage_id=lineage,
            title=title,
            ingredient_measures=tuple(measures[version]),
            category_ids=frozenset(category_ids or ()),
            action_type_ids=frozenset(action_ids or ()),
            servings=servings,
            base_recipe_version_id=base,
        )
        for version, recipe, lineage, title, category_ids, action_ids, servings, base in rows
    }


def load_content_data(session: Session, user_id: UUID, policy: ContentPolicy) -> ContentData:
    """Keep signed history separate from the strictly positive retrieval anchors."""

    capacity = min(
        HISTORY_LIMIT,
        recommendations.MAX_RECOMMENDATION_PROFILE_RECORDS,
        recommendations.MAX_RECOMMENDATION_CANDIDATES - MAX_RECOMMENDATIONS,
    )
    rows = _history_rows(session, user_id, capacity)
    sources = _load_features(session, tuple(row.version_id for row in rows), current_only=False)
    history = tuple(
        ContentSignal(sources[row.version_id], row.saved, row.rating, row.viewed, row.adaptations)
        for row in rows
        if row.version_id in sources
    )
    positive = tuple(
        signal.recipe.recipe_version_id for signal in history if signal_weight(signal, policy) > 0
    )
    ids, _ = recommendations.load_recommendation_shortlist(
        session, user_id, positive_source_ids=positive, history_size=len(history)
    )
    candidates = _load_features(session, ids, current_only=True)
    ingredients = {
        measure.ingredient_id
        for source in sources.values()
        for measure in source.ingredient_measures
    }
    staples = (
        frozenset(
            key
            for key in session.scalars(
                select(IngredientCatalogName.canonical_ingredient_id).where(
                    IngredientCatalogName.canonical_ingredient_id.in_(ingredients),
                    IngredientCatalogName.normalized_name.in_(recommendations.STAPLE_NAMES),
                )
            )
            if key is not None
        )
        if ingredients
        else frozenset()
    )
    return ContentData(
        candidates=tuple(candidates[key] for key in ids if key in candidates),
        history=history,
        staple_ingredient_ids=staples,
    )
