"""Replay fictional histories one interaction at a time with the four offline scorers."""

from fractions import Fraction
from typing import Literal, TypedDict
from uuid import UUID

from app.services.recommendation_scoring import BaselineScoredItem

from .comparison_fixture import (
    BACKGROUND_COOKS,
    DISH_NUMBERS,
    EXAMPLES,
    INGREDIENT_NAMES,
    SEED,
    STEPS,
    ExampleCook,
    comparison_snapshot,
    replay_snapshot,
)
from .dataset import EvaluationSnapshot, SnapshotEvent
from .models.baseline_v1 import BaselineV1Model
from .models.collaborative_v1 import (
    MIN_PROFILE_SIGNAL_ITEMS,
    CollaborativeV1Model,
    score_collaborative_candidate_detail,
)
from .models.content_based_v1 import ContentBasedV1Model, content_similarity
from .models.hybrid_v1 import HybridRecommendation, HybridV1Model
from .protocol import ModelTrainingData, derive_model_seed
from .readiness import assess_readiness
from .reporting import utc_timestamp
from .split import EvaluationSplit, UserEvaluationCase, split_snapshot

_TOP = 4
_MODELS = (BaselineV1Model(), ContentBasedV1Model(), CollaborativeV1Model(), HybridV1Model())
type _Positions = dict[UUID, list[int]]


class ComparisonModel(TypedDict):
    id: str
    version: str


class _RankedDish(TypedDict):
    dish: int
    title: str
    positions: list[int]


class ComparisonAction(_RankedDish):
    kind: Literal["save", "rating"]
    rating: int | None


class ComparisonPick(_RankedDish):
    reason: str
    route: str
    previous: int | None


class ComparisonStep(TypedDict):
    candidate_count: int
    action: ComparisonAction | None
    rankings: list[list[ComparisonPick]]


class ComparisonProfile(TypedDict):
    key: str
    name: str
    steps: list[ComparisonStep]
    later_save: ComparisonAction


class ComparisonData(TypedDict):
    cutoff: str
    seed: int
    digest: str
    models: list[ComparisonModel]
    catalog_size: int
    background_cooks: int
    profiles: list[ComparisonProfile]


def _action(event: SnapshotEvent, title: str, previous: _Positions) -> ComparisonAction:
    """Assess an action against the complete lists that preceded it."""
    if event.event_type == "save" and event.saved_value:
        kind: Literal["save", "rating"] = "save"
    elif event.event_type == "rating" and (event.rating_value or 0) >= 4:
        kind = "rating"
    else:
        raise ValueError("The walkthrough illustrates saves and high ratings only.")
    return ComparisonAction(
        dish=DISH_NUMBERS[event.recipe_version_id],
        title=title,
        kind=kind,
        rating=event.rating_value,
        positions=previous[event.recipe_version_id],
    )


def _baseline_reason(item: BaselineScoredItem) -> tuple[str, str]:
    if item.strongest_source_kind is None:
        return "catalog", (
            f"{item.rating_count} ratings, {item.save_count} saves and {item.view_count} views."
        )
    source = {"save": "saved", "rating": "highly rated"}[item.strongest_source_kind]
    count = item.ingredient_overlap_count
    match = "1 ingredient" if count == 1 else f"{count} ingredients"
    return "ingredient", f"A {source} recipe shares {match}. Catalog score {item.global_score:.2f}."


def _hybrid_reason(
    pick: HybridRecommendation, baseline: int, content: int, collaborative: int
) -> tuple[str, str]:
    if pick.route == "fallback":
        return pick.route, f"No history. Follows the baseline at #{baseline}."
    if pick.route == "content_fallback":
        return pick.route, (
            f"No signal from similar cooks. Content #{content} and baseline #{baseline}."
        )
    return (
        pick.route,
        f"Content #{content}, collaborative #{collaborative} and baseline #{baseline}.",
    )


class _Comparison:
    def __init__(self, split: EvaluationSplit) -> None:
        training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
        self.titles = {r.id: r.title for r in training.recipes}
        baseline, content, collaborative, hybrid = _MODELS
        self.baseline = baseline.fit(
            training, seed=derive_model_seed(SEED, baseline.metadata.model_id)
        )
        self.content = content.fit(
            training, seed=derive_model_seed(SEED, content.metadata.model_id)
        )
        self.collaborative = collaborative.fit(
            training, seed=derive_model_seed(SEED, collaborative.metadata.model_id)
        )
        self.hybrid = hybrid.fit(training, seed=derive_model_seed(SEED, hybrid.metadata.model_id))

    def _content_reason(self, user: UUID, dish: UUID) -> tuple[str, str]:
        model = self.content
        profile = model.signals_by_user.get(user, ())
        if not profile:
            prior = model.global_prior_by_recipe.get(dish, 0)
            return "prior", f"No history. The group's net preference score is {prior:+d}."

        # Every dish is a first edition. Show an actual match beyond that common term.
        candidate = model.features_by_recipe[dish]
        matches = []
        for signal in profile:
            source = model.features_by_recipe[signal.recipe_version_id]
            if (
                candidate.ingredient_ids & source.ingredient_ids
                or candidate.title_tokens & source.title_tokens
            ):
                matches.append((signal.weight * content_similarity(candidate, source), source))
        if not matches:
            return "similarity", "Only the version number matches. Group scores break ties."
        _, source = max(matches, key=lambda match: match[0])
        shared = sorted(
            INGREDIENT_NAMES[key] for key in candidate.ingredient_ids & source.ingredient_ids
        )
        if shared:
            return "similarity", f"Shares {' and '.join(shared[:2])} with {source.title}."
        word = min(candidate.title_tokens & source.title_tokens)
        return "similarity", f"Shares the word “{word}” with {source.title}."

    def _collaborative_reason(self, user: UUID, dish: UUID) -> tuple[str, str]:
        model = self.collaborative
        target = model.signals_by_user.get(user, {})
        if len(target) < MIN_PROFILE_SIGNAL_ITEMS:
            return "content_fallback", (
                f"Fewer than {MIN_PROFILE_SIGNAL_ITEMS} past recipes. Follows content order."
            )
        similarities: dict[UUID, Fraction | None] = {}
        detail = score_collaborative_candidate_detail(
            candidate_id=dish,
            user_id=user,
            target=target,
            signals_by_user=model.signals_by_user,
            profiles_by_recipe=model.profiles_by_recipe,
            similarity_cache=similarities,
        )
        if not detail.has_usable_evidence:
            return "content_fallback", "No clear signal from other cooks. Content breaks ties."
        count = sum(value is not None for value in similarities.values())
        cooks = "1 cook" if count == 1 else f"{count} cooks"
        return "neighbors", f"{cooks} contributed. Net neighbor score {float(detail.score):+.2f}."

    def rank(
        self, case: UserEvaluationCase, previous: _Positions | None
    ) -> tuple[list[list[ComparisonPick]], _Positions]:
        user = case.user_id
        pool = case.candidate_ids
        if len(pool) <= _TOP:
            raise ValueError("The comparison needs more candidates than displayed positions.")

        baseline = self.baseline.recommend(user_id=user, candidate_ids=pool, limit=len(pool))
        content = self.content.rank(user_id=user, candidate_ids=pool, limit=len(pool))
        neighbors = self.collaborative.rank(user_id=user, candidate_ids=pool, limit=len(pool))
        hybrid = self.hybrid.recommend(user_id=user, candidate_ids=pool, limit=len(pool))
        orders = (
            tuple(row.recipe_version_id for row in baseline),
            content,
            neighbors,
            tuple(row.recipe_version_id for row in hybrid),
        )
        # Retain full ranks only until the next interaction. A new card may have been 48th.
        positions = {dish: [order.index(dish) + 1 for order in orders] for dish in pool}

        def pick(index: int, dish: UUID, evidence: tuple[str, str]) -> ComparisonPick:
            route, reason = evidence
            return ComparisonPick(
                dish=DISH_NUMBERS[dish],
                title=self.titles[dish],
                positions=positions[dish],
                reason=reason,
                route=route,
                previous=previous[dish][index] if previous is not None else None,
            )

        rankings = [
            [pick(0, row.recipe_version_id, _baseline_reason(row)) for row in baseline[:_TOP]],
            [pick(1, key, self._content_reason(user, key)) for key in content[:_TOP]],
            [pick(2, key, self._collaborative_reason(user, key)) for key in neighbors[:_TOP]],
            [
                pick(
                    3,
                    row.recipe_version_id,
                    _hybrid_reason(row, *positions[row.recipe_version_id][:3]),
                )
                for row in hybrid[:_TOP]
            ],
        ]
        return rankings, positions


def _timeline(snapshot: EvaluationSnapshot, cook: ExampleCook) -> ComparisonProfile:
    steps: list[ComparisonStep] = []
    previous: _Positions | None = None
    for index in range(STEPS + 1):
        split = split_snapshot(replay_snapshot(snapshot, cook, index))
        (case,) = (case for case in split.cases if case.user_id == cook.user_id)
        comparison = _Comparison(split)
        action = None
        if previous is not None:
            event = next(e for e in reversed(split.training_events) if e.user_id == cook.user_id)
            action = _action(event, comparison.titles[event.recipe_version_id], previous)
        rankings, previous = comparison.rank(case, previous)
        steps.append(
            ComparisonStep(
                candidate_count=len(case.candidate_ids), action=action, rankings=rankings
            )
        )

    assert previous is not None
    (holdout,) = (event for event in split.holdout_events if event.user_id == cook.user_id)
    later_save = _action(holdout, comparison.titles[holdout.recipe_version_id], previous)
    if later_save["kind"] != "save":
        raise ValueError("The last action must be a held-out save.")
    return ComparisonProfile(key=cook.key, name=cook.name, steps=steps, later_save=later_save)


def comparison_data() -> ComparisonData:
    """Keep the complete simulation and all fitting details out of the published data."""
    snapshot = comparison_snapshot()
    if assess_readiness(snapshot).status != "ready":
        raise ValueError("The fictional cohort failed the collaborative readiness checks.")
    return ComparisonData(
        cutoff=utc_timestamp(snapshot.cutoff),
        seed=SEED,
        digest=snapshot.sha256,
        models=[
            ComparisonModel(id=model.metadata.model_id, version=model.metadata.version)
            for model in _MODELS
        ],
        catalog_size=len(snapshot.recipes),
        background_cooks=BACKGROUND_COOKS,
        profiles=[_timeline(snapshot, cook) for cook in EXAMPLES],
    )
