"""Generate the static comparison exclusively from the fixed fictional cohort."""

from fractions import Fraction
from typing import TypedDict
from uuid import UUID

from app.services.recommendation_scoring import BaselineScoredItem

from .comparison_fixture import (
    DISH_NUMBERS,
    EXAMPLES,
    INGREDIENT_NAMES,
    SEED,
    ExampleCook,
    comparison_snapshot,
)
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


class ComparisonModel(TypedDict):
    id: str
    version: str


class ComparisonPick(TypedDict):
    dish: int
    title: str
    positions: list[int]
    reason: str
    route: str
    hit: bool


class ComparisonProfile(TypedDict):
    key: str
    name: str
    candidate_count: int
    history: list[str]
    later_save: str
    rankings: list[list[ComparisonPick]]


class ComparisonData(TypedDict):
    cutoff: str
    seed: int
    digest: str
    models: list[ComparisonModel]
    profiles: list[ComparisonProfile]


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
        return pick.route, f"No neighbor signal. Content #{content} and baseline #{baseline}."
    return (
        pick.route,
        f"Content #{content}, collaborative #{collaborative} and baseline #{baseline}.",
    )


class _Comparison:
    def __init__(self, split: EvaluationSplit) -> None:
        training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
        self.training = training
        self.titles = {r.id: r.title for r in training.recipes}
        self.baseline = BaselineV1Model().fit(
            training, seed=derive_model_seed(SEED, BaselineV1Model.metadata.model_id)
        )
        self.content = ContentBasedV1Model().fit(
            training, seed=derive_model_seed(SEED, ContentBasedV1Model.metadata.model_id)
        )
        self.collaborative = CollaborativeV1Model().fit(
            training, seed=derive_model_seed(SEED, CollaborativeV1Model.metadata.model_id)
        )
        self.hybrid = HybridV1Model().fit(
            training, seed=derive_model_seed(SEED, HybridV1Model.metadata.model_id)
        )

    def _history(self, user: UUID) -> list[str]:
        history = []
        for event in self.training.events:
            if event.user_id != user:
                continue
            title = self.titles[event.recipe_version_id]
            if event.event_type == "save" and event.saved_value:
                history.append(f"Saved {title}")
            elif event.event_type == "rating" and (event.rating_value or 0) >= 4:
                history.append(f"Rated {title} {event.rating_value}/5")
            else:
                raise ValueError("The walkthrough illustrates saves and high ratings only.")
        return history

    def _content_reason(self, user: UUID, dish: UUID) -> tuple[str, str]:
        model = self.content
        profile = model.signals_by_user.get(user, ())
        if not profile:
            prior = model.global_prior_by_recipe.get(dish, 0)
            return "prior", f"No history. The group's net preference score is {prior:+d}."

        # Show one real contribution to the signed sum, never a substitute score.
        candidate = model.features_by_recipe[dish]
        strongest = max(
            profile,
            key=lambda signal: (
                signal.weight
                * content_similarity(candidate, model.features_by_recipe[signal.recipe_version_id])
            ),
        )
        source = model.features_by_recipe[strongest.recipe_version_id]
        shared = sorted(
            INGREDIENT_NAMES[key] for key in candidate.ingredient_ids & source.ingredient_ids
        )
        if shared:
            return "similarity", f"Shares {' and '.join(shared[:2])} with {source.title}."
        words = sorted(candidate.title_tokens & source.title_tokens)
        if words:
            return "similarity", f"Shares the word “{words[0]}” with {source.title}."
        return "similarity", "Only the version number matches. Group scores break ties."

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
            return "content_fallback", "No net neighbor signal. Content breaks ties."
        count = sum(value is not None for value in similarities.values())
        cooks = "1 cook" if count == 1 else f"{count} cooks"
        return "neighbors", f"{cooks} contributed. Net neighbor score {float(detail.score):+.2f}."

    def profile(self, cook: ExampleCook, case: UserEvaluationCase) -> ComparisonProfile:
        user = cook.user_id
        pool = case.candidate_ids
        if len(pool) <= _TOP:
            raise ValueError("The comparison needs more candidates than displayed positions.")

        history = self._history(user)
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
        # Compute movement across the complete shared pool. Export only the visible cards.
        positions = {dish: [order.index(dish) + 1 for order in orders] for dish in pool}

        def pick(dish: UUID, evidence: tuple[str, str]) -> ComparisonPick:
            route, reason = evidence
            return ComparisonPick(
                dish=DISH_NUMBERS[dish],
                title=self.titles[dish],
                positions=positions[dish],
                reason=reason,
                route=route,
                hit=dish in case.relevant_ids,
            )

        (later_save,) = case.relevant_ids
        return ComparisonProfile(
            key=cook.key,
            name=cook.name,
            candidate_count=len(pool),
            history=history,
            later_save=self.titles[later_save],
            rankings=[
                [pick(row.recipe_version_id, _baseline_reason(row)) for row in baseline[:_TOP]],
                [pick(key, self._content_reason(user, key)) for key in content[:_TOP]],
                [pick(key, self._collaborative_reason(user, key)) for key in neighbors[:_TOP]],
                [
                    pick(
                        row.recipe_version_id,
                        _hybrid_reason(row, *positions[row.recipe_version_id][:3]),
                    )
                    for row in hybrid[:_TOP]
                ],
            ],
        )


def comparison_data() -> ComparisonData:
    """Keep the complete simulation and all fitting details out of the published data."""

    snapshot = comparison_snapshot()
    if assess_readiness(snapshot).status != "ready":
        raise ValueError("The fictional cohort failed the collaborative readiness checks.")
    split = split_snapshot(snapshot)
    cases = {case.user_id: case for case in split.cases}
    comparison = _Comparison(split)
    models = (comparison.baseline, comparison.content, comparison.collaborative, comparison.hybrid)
    return ComparisonData(
        cutoff=utc_timestamp(split.cutoff),
        seed=SEED,
        digest=snapshot.sha256,
        models=[
            ComparisonModel(id=model.metadata.model_id, version=model.metadata.version)
            for model in models
        ],
        profiles=[comparison.profile(cook, cases[cook.user_id]) for cook in EXAMPLES],
    )
