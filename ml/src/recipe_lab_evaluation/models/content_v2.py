"""Translate a validated v4 temporal split to the backend's content-v2 scorer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from app.services.content_scoring import (
    HISTORY_LIMIT,
    ContentPick,
    ContentPolicy,
    ContentRecipe,
    ContentSignal,
    score_content,
)

from ..dataset import SnapshotRecipe
from ..split import EvaluationSplit, UserEvaluationCase
from .baseline_v1 import recommendation_measure


def _features(recipe: SnapshotRecipe) -> ContentRecipe:
    if recipe.recipe_id is None or recipe.lineage_id is None:
        raise ValueError("content-v2 requires snapshot v4 recipe and lineage IDs")
    return ContentRecipe(
        recipe_version_id=recipe.id,
        recipe_id=recipe.recipe_id,
        lineage_id=recipe.lineage_id,
        title=recipe.title,
        ingredient_measures=tuple(recommendation_measure(m) for m in recipe.ingredient_measures),
        category_ids=frozenset(recipe.category_ids),
        action_type_ids=frozenset(recipe.action_type_ids),
        servings=recipe.servings,
        base_recipe_version_id=recipe.base_recipe_version_id,
    )


@dataclass(slots=True)
class _History:
    latest: datetime
    saved: bool | None = None
    rating: int | None = None
    viewed: bool = False
    adaptations: set[UUID] = field(default_factory=set)

    @property
    def priority(self) -> int:
        # Match the per-version history query. A cleared rating alone consumes no slot.
        if self.saved is True or self.rating is not None:
            return 0
        if self.saved is False or self.adaptations:
            return 1
        return 2 if self.viewed else 3


def content_inputs(
    split: EvaluationSplit, case: UserEvaluationCase, *, history_limit: int = HISTORY_LIMIT
) -> tuple[tuple[ContentRecipe, ...], tuple[ContentSignal, ...]]:
    """Read candidates from the split, and signed evidence from the training prefix only."""

    if not 0 <= history_limit <= HISTORY_LIMIT:
        raise ValueError("history limit is outside the content-v2 serving bounds")
    catalog = {row.id: row for row in split.recipes}
    if any(
        row.created_at >= split.cutoff
        or row.published_at is None
        or row.published_at >= split.cutoff
        for row in catalog.values()
    ):
        raise ValueError("content-v2 requires v4 features published before the cutoff")
    if not catalog.keys() >= set(case.candidate_ids):
        raise ValueError("candidate outside the cutoff catalog")
    rows: dict[UUID, _History] = {}
    events = (event for event in split.training_events if event.user_id == case.user_id)
    for event in sorted(events, key=lambda row: (row.occurred_at, row.id)):
        if event.occurred_at >= split.cutoff:
            raise ValueError("content-v2 history must be strictly before the cutoff")
        source = event.recipe_version_id
        if source not in catalog:
            raise ValueError("history outside the cutoff catalog")
        state = rows.setdefault(source, _History(event.occurred_at))
        state.latest = event.occurred_at
        if event.event_type == "save":
            state.saved = event.saved_value
        elif event.event_type == "rating":
            state.rating = event.rating_value
        elif event.event_type == "view":
            state.viewed = True
        else:
            child = event.related_recipe_version_id
            if (
                child is None
                or child not in catalog
                or catalog[child].relation_kind != "adaptation"
                or catalog[child].base_recipe_version_id != source
            ):
                raise ValueError("fork must identify a readable adaptation of the exact source")
            other = rows.setdefault(child, _History(event.occurred_at))
            other.latest = event.occurred_at
            other.adaptations.add(source)
            state.adaptations.add(child)

    if rows.keys() & set(case.candidate_ids):
        raise ValueError("training interactions must be excluded before candidate ranking")
    latest = datetime.max.replace(tzinfo=UTC)
    ordered = sorted(
        ((key, state) for key, state in rows.items() if state.priority < 3),
        key=lambda pair: (pair[1].priority, latest - pair[1].latest, pair[0]),
    )
    history = tuple(
        ContentSignal(
            recipe=_features(catalog[key]),
            saved=state.saved,
            rating=state.rating,
            viewed=state.viewed,
            adaptations=len(state.adaptations),
        )
        for key, state in ordered[:history_limit]
    )
    return tuple(_features(catalog[key]) for key in case.candidate_ids), history


def rank_content(
    split: EvaluationSplit,
    case: UserEvaluationCase,
    policy: ContentPolicy,
    limit: int = 4,
    *,
    personal_only: bool = False,
    staple_ingredient_ids: frozenset[UUID] = frozenset(),
    history_limit: int = HISTORY_LIMIT,
) -> tuple[ContentPick, ...]:
    candidates, history = content_inputs(split, case, history_limit=history_limit)
    return score_content(
        candidates,
        history,
        limit,
        policy=policy,
        personal_only=personal_only,
        staple_ingredient_ids=staple_ingredient_ids,
    )
