"""Replay only explainable Home picks, accounting for each missing slot once."""

from collections import defaultdict
from dataclasses import dataclass, replace
from uuid import UUID

from app.services.content_scoring import (
    SERVING_POLICY,
    ContentPolicy,
    ContentRecipe,
    ContentSignal,
    score_content,
    signal_weight,
)
from app.services.recommendation_scoring import (
    BASELINE_STRATEGY,
    MAX_RECOMMENDATIONS,
    BaselineCandidate,
    score_baseline_recommendations,
)

from .dataset import SnapshotEvent
from .models.baseline_v1 import BaselineV1Model
from .models.content_v2 import content_inputs
from .protocol import ModelTrainingData
from .retrieval import DEFAULT_CANDIDATE_LIMIT, DEFAULT_PROFILE_LIMIT, RANK_LIMIT, _profile
from .split import EvaluationSplit, UserEvaluationCase

_WEAK_VIEWS = replace(SERVING_POLICY, view_weight=1)


@dataclass(frozen=True, slots=True)
class Shelf:
    """Only displayed exact editions and counts of slots lost at each filter."""

    ids: tuple[UUID, ...]
    abstained: int = 0
    nonpositive: int = 0
    unexplained: int = 0
    family_limited: int = 0
    exhausted: int = 0

    def __post_init__(self) -> None:
        gaps = (
            self.abstained,
            self.nonpositive,
            self.unexplained,
            self.family_limited,
            self.exhausted,
        )
        if min(gaps) < 0 or len(self.ids) + sum(gaps) != RANK_LIMIT:
            raise ValueError("every shelf slot must be counted exactly once")


def _baseline(
    catalog: dict[UUID, BaselineCandidate], case: UserEvaluationCase, events: list[SnapshotEvent]
) -> Shelf:
    # The same bounded source selection as the baseline replay. Score the complete
    # eligible pool so normalization uses the same maxima as replay_rankings.full.
    profile = _profile(
        events, catalog, DEFAULT_CANDIDATE_LIMIT - MAX_RECOMMENDATIONS, DEFAULT_PROFILE_LIMIT
    )
    pool = tuple(catalog[key] for key in case.candidate_ids)
    ranking = score_baseline_recommendations(
        replace(profile, candidates=pool), RANK_LIMIT, personal_only=True
    )
    available = min(RANK_LIMIT, len(pool))
    ids = tuple(item.recipe_version_id for item in ranking.items)
    # Baseline has a positive global prior even without any ingredient match.
    return Shelf(
        ids,
        exhausted=RANK_LIMIT - available,
        abstained=0 if ranking.personalized else available,
        unexplained=available - len(ids) if ranking.personalized else 0,
    )


def _content(
    pool: tuple[ContentRecipe, ...], history: tuple[ContentSignal, ...], policy: ContentPolicy
) -> Shelf:
    picks = score_content(pool, history, RANK_LIMIT, policy=policy, personal_only=True)
    ids = tuple(item.recipe_version_id for item in picks)
    if len(ids) == RANK_LIMIT:
        return Shelf(ids)

    # Attribute lost capacity, not rejected candidates. Cap each stage at four
    # before taking differences. A lower ranked match can displace an ungrounded
    # leader, so test personal eligibility across the whole pool at each stage.
    available = min(RANK_LIMIT, len(pool))
    exhausted = RANK_LIMIT - available
    if not any(signal_weight(item, policy) > 0 for item in history):
        return Shelf(ids, exhausted=exhausted, abstained=available)

    uncapped = replace(policy, diversity=False)
    ranked = score_content(pool, history, RANK_LIMIT, policy=uncapped)
    positive = sum(item.score > 0 for item in ranked)
    grounded = len(score_content(pool, history, RANK_LIMIT, policy=uncapped, personal_only=True))
    return Shelf(
        ids,
        exhausted=exhausted,
        nonpositive=available - positive,
        unexplained=positive - grounded,
        family_limited=grounded - len(ids),
    )


def rank_window(split: EvaluationSplit) -> dict[str, dict[UUID, Shelf]]:
    """Use the same unseen, current editions for all policies, without reading labels."""
    histories: dict[UUID, list[SnapshotEvent]] = defaultdict(list)
    for event in sorted(split.training_events, key=lambda row: (row.occurred_at, row.id)):
        if event.occurred_at >= split.cutoff:
            raise ValueError("all training events must precede the cutoff")
        histories[event.user_id].append(event)
    training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
    baseline = BaselineV1Model().fit(training, seed=0)
    catalog = {row.recipe_version_id: row for row in baseline.candidates}
    results: dict[str, dict[UUID, Shelf]] = {
        BASELINE_STRATEGY: {},
        "ignore_views": {},
        "weak_views": {},
        "view_only_fallback": {},
    }
    for case in split.cases:
        user = case.user_id
        events = histories[user]
        pool, history = content_inputs(split, case)
        results[BASELINE_STRATEGY][user] = _baseline(catalog, case, events)
        ignore = _content(pool, history, SERVING_POLICY)
        weak = _content(pool, history, _WEAK_VIEWS)
        # Decide from the entire prefix, before compaction or source truncation.
        # A prior removal, cleared rating or dislike must never trigger the fallback.
        views_only = bool(events) and all(e.event_type == "view" for e in events)
        results["ignore_views"][user] = ignore
        results["weak_views"][user] = weak
        results["view_only_fallback"][user] = weak if views_only else ignore
    return results
