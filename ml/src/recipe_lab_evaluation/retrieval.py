"""Offline replay of the research baseline's two-lane retrieval policy."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import batched
from uuid import UUID

from app.services.recommendation_scoring import (
    MAX_RECOMMENDATIONS,
    BaselineCandidate,
    BaselineNormalization,
    BaselineProfileEvent,
    BaselineProfileRating,
    BaselineScoringInput,
    BaselineSource,
    score_baseline_recommendations,
)

from .dataset import SnapshotEvent
from .models.baseline_v1 import BaselineV1Model
from .protocol import ModelTrainingData
from .split import EvaluationSplit

# Pin the serving defaults independently of the operator's local environment.
SHORTLIST_POLICY = "baseline-v1-shortlist-v1"
DEFAULT_CANDIDATE_LIMIT = 2_000
DEFAULT_PROFILE_LIMIT = 5_000
PERSONALIZED_LANE_DIVISOR = 2
RANK_LIMIT = 4
_LATEST = datetime.max.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ReplayRanking:
    user_id: UUID
    full: tuple[UUID, ...]
    bounded: tuple[UUID, ...]
    shortlist: tuple[UUID, ...]


def _profile_rows(history: list[SnapshotEvent], capacity: int) -> tuple[SnapshotEvent, ...]:
    """Reconstruct saves, positive ratings, and distinct forks/views in serving order."""

    if capacity == 0:
        return ()
    saves: dict[UUID, SnapshotEvent] = {}
    ratings: dict[UUID, SnapshotEvent] = {}
    recent: dict[tuple[UUID, str, UUID | None], SnapshotEvent] = {}
    for event in history:  # Ascending (occurred_at, id) within the training prefix.
        version = event.recipe_version_id
        if event.event_type == "save":
            if event.saved_value:
                saves.setdefault(version, event)
            else:
                saves.pop(version, None)
        elif event.event_type == "rating":
            if event.rating_value is None:
                ratings.pop(version, None)
            else:
                # Updating a rating preserves the row's creation time until deletion.
                original = ratings.get(version, event)
                ratings[version] = replace(original, rating_value=event.rating_value)
        else:
            recent[version, event.event_type, event.related_recipe_version_id] = event

    # Subtract from the same reference to order UTC timestamps descending without
    # floating-point conversion, preserving smaller UUIDs first on exact ties.
    positive_ratings = (row for row in ratings.values() if (row.rating_value or 0) >= 4)
    ordered = sorted(
        (*saves.values(), *positive_ratings, *recent.values()),
        key=lambda row: (
            ("save", "rating", "fork", "view").index(row.event_type),
            -(row.rating_value or 0),
            _LATEST - row.occurred_at,
            row.recipe_version_id,
            row.related_recipe_version_id is None,
            row.related_recipe_version_id,
        ),
    )
    return tuple(ordered[:capacity])


def _profile(
    history: list[SnapshotEvent],
    catalog: dict[UUID, BaselineCandidate],
    source_capacity: int,
    profile_limit: int,
) -> BaselineScoringInput:
    rows = _profile_rows(history, min(profile_limit, source_capacity))
    # A fork consumes one profile row but can contribute two distinct sources.
    sources = dict.fromkeys(
        version
        for row in rows
        for version in (row.recipe_version_id, row.related_recipe_version_id)
        if version is not None
    )
    return BaselineScoringInput(
        candidates=(),
        saved_recipe_version_ids=frozenset(
            row.recipe_version_id for row in rows if row.event_type == "save"
        ),
        ratings=tuple(
            BaselineProfileRating(row.recipe_version_id, row.rating_value)
            for row in rows
            if row.rating_value is not None
        ),
        events=tuple(
            BaselineProfileEvent(
                row.recipe_version_id, row.event_type, row.related_recipe_version_id
            )
            for row in rows
            if row.event_type in ("fork", "view")
        ),
        historical_sources=tuple(
            BaselineSource(version, catalog[version].ingredient_ids)
            for version in tuple(sources)[:source_capacity]
        ),
    )


def _shortlist(
    pool: tuple[BaselineCandidate, ...],
    normalization: BaselineNormalization,
    sources: tuple[BaselineSource, ...],
    capacity: int,
) -> tuple[UUID, ...]:
    # Score global support in batches within the production scorer's result
    # bound. Every batch uses the entire eligible pool's normalization.
    scores = {
        item.recipe_version_id: item.global_score
        for batch in batched(pool, MAX_RECOMMENDATIONS)
        for item in score_baseline_recommendations(
            BaselineScoringInput(batch, frozenset(), (), (), normalization),
            MAX_RECOMMENDATIONS,
        ).items
    }
    ordered = sorted(
        pool,
        key=lambda recipe: (
            -scores[recipe.recipe_version_id],
            recipe.title.strip(" ").lower(),
            recipe.title.strip(" "),
            recipe.version_number,
            recipe.recipe_version_id,
        ),
    )
    global_ids = tuple(candidate.recipe_version_id for candidate in ordered[:capacity])
    if len(global_ids) < capacity or not sources:
        return global_ids

    anchors = frozenset(i for source in sources for i in source.ingredient_ids)
    # Stable sort retains global order on tied overlap, including across batches.
    overlap = {
        candidate.recipe_version_id: len(candidate.ingredient_ids & anchors)
        for candidate in ordered
    }
    personalized = sorted(
        (version for version, count in overlap.items() if count),
        key=overlap.__getitem__,
        reverse=True,
    )[: capacity // PERSONALIZED_LANE_DIVISOR]
    return tuple(dict.fromkeys((*personalized, *global_ids)))[:capacity]


def _rank(data: BaselineScoringInput, *, personal_only: bool) -> tuple[UUID, ...]:
    result = score_baseline_recommendations(data, RANK_LIMIT, personal_only=personal_only)
    return tuple(item.recipe_version_id for item in result.items)


def replay_rankings(
    split: EvaluationSplit,
    *,
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
    profile_limit: int = DEFAULT_PROFILE_LIMIT,
    personal_only: bool = False,
) -> tuple[ReplayRanking, ...]:
    """Score one population twice, changing only whether retrieval bounds apply.

    The split owns current-edition eligibility and all-history exclusions. This
    replay defaults to the research ranking before the Home explanation filter.
    """

    if type(candidate_limit) is not int or candidate_limit < 1:
        raise ValueError("candidate_limit must be a positive integer")
    if type(profile_limit) is not int or profile_limit < 0:
        raise ValueError("profile_limit must be a nonnegative integer")
    if any(
        recipe.created_at >= split.cutoff
        or (recipe.published_at is not None and recipe.published_at >= split.cutoff)
        for recipe in split.recipes
    ) or any(event.occurred_at >= split.cutoff for event in split.training_events):
        raise ValueError("replay inputs must be strictly before the cutoff")

    training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
    fitted = BaselineV1Model().fit(training, seed=0)
    catalog = {candidate.recipe_version_id: candidate for candidate in fitted.candidates}
    stable_ids = {recipe.id: recipe.recipe_id or recipe.id for recipe in split.recipes}
    histories: dict[UUID, list[SnapshotEvent]] = defaultdict(list)
    for event in sorted(training.events, key=lambda row: (row.occurred_at, row.id)):
        histories[event.user_id].append(event)

    source_capacity = max(0, candidate_limit - MAX_RECOMMENDATIONS)
    rankings: list[ReplayRanking] = []
    for case in split.cases:
        if len({stable_ids[i] for i in case.candidate_ids}) != len(case.candidate_ids):
            raise ValueError("replay candidates must be unique by stable recipe")
        pool = tuple(catalog[version] for version in case.candidate_ids)
        profile = _profile(histories[case.user_id], catalog, source_capacity, profile_limit)
        normalization = BaselineNormalization(
            maximum_save_count=max((item.save_count for item in pool), default=0),
            maximum_fork_count=max((item.fork_count for item in pool), default=0),
            maximum_view_count=max((item.view_count for item in pool), default=0),
        )
        shortlist = _shortlist(
            pool,
            normalization,
            profile.historical_sources,
            candidate_limit - len(profile.historical_sources),
        )
        data = replace(profile, candidates=pool, normalization=normalization)
        full = _rank(data, personal_only=personal_only)
        bounded = (
            full
            if len(shortlist) == len(pool)
            else _rank(
                replace(data, candidates=tuple(catalog[i] for i in shortlist)),
                personal_only=personal_only,
            )
        )
        rankings.append(ReplayRanking(case.user_id, full, bounded, shortlist))
    return tuple(rankings)
