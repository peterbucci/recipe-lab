"""Pure content-v2 scoring for an already eligible pool and one signed history."""

import re
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from math import fsum, isfinite
from typing import Literal
from uuid import UUID

from app.services.recommendation_scoring import (
    MAX_RECOMMENDATIONS,
    SCORE_QUANTUM,
    RecommendationIngredientMeasure,
    RecommendationReasonCode,
)

CONTENT_STRATEGY: Literal["content-v2"] = "content-v2"
HISTORY_LIMIT = 48
_TITLE_TOKEN = re.compile(r"[^\W_]+")
type ContentReasonCode = (
    RecommendationReasonCode | Literal["similar_method", "similar_category", "related_recipe"]
)


@dataclass(frozen=True, slots=True)
class ContentRecipe:
    recipe_version_id: UUID
    recipe_id: UUID
    lineage_id: UUID
    title: str
    ingredient_measures: tuple[RecommendationIngredientMeasure, ...]
    category_ids: frozenset[UUID]
    action_type_ids: frozenset[UUID]
    servings: Decimal | None
    base_recipe_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class ContentSignal:
    """Latest preference state for one exact, publicly readable history edition."""

    recipe: ContentRecipe
    saved: bool | None = None
    rating: int | None = None
    viewed: bool = False
    adaptations: int = 0


@dataclass(frozen=True, slots=True)
class ContentPolicy:
    frequency_weighted: bool = False
    categories: bool = False
    actions: bool = False
    quantities: bool = False
    relationships: bool = False
    neutral_unsaves: bool = False
    view_weight: int = 1
    diversity: bool = False


# Experiment parameters are fixed separately from the decision to enable serving.
SERVING_POLICY = ContentPolicy(
    frequency_weighted=True,
    categories=True,
    actions=True,
    quantities=True,
    relationships=True,
    neutral_unsaves=True,
    view_weight=0,
    diversity=True,
)


@dataclass(frozen=True, slots=True)
class ContentPick:
    recipe_version_id: UUID
    score: Decimal
    reason_code: ContentReasonCode | None


def signal_weight(signal: ContentSignal, policy: ContentPolicy) -> int:
    """Use the same net preference when choosing retrieval anchors and ranking."""

    weight = 4 * signal.adaptations
    if signal.saved is True:
        weight += 3
    elif signal.saved is False and not policy.neutral_unsaves:
        weight -= 3
    if signal.rating is not None:
        weight += 2 * (signal.rating - 3)
    if signal.viewed:
        weight += policy.view_weight
    return weight


def _ingredient_reason(signal: ContentSignal) -> RecommendationReasonCode | None:
    if signal.saved:
        return "similar_saved"
    if signal.rating is not None and signal.rating >= 4:
        return "similar_rated"
    if signal.adaptations:
        return "similar_adapted"
    return "similar_viewed" if signal.viewed else None


# Exact unit and package identities are required. No conversion metadata or density
# assumptions are available to both the serving and snapshot adapters.
type _MeasureKey = tuple[int, int, int | None]
type _Bounds = tuple[float, float]


def _amounts(recipe: ContentRecipe) -> dict[_MeasureKey, _Bounds]:
    servings = recipe.servings
    if servings is None or not servings.is_finite() or servings <= 0:
        return {}
    amounts: dict[_MeasureKey, _Bounds] = {}
    for measure in recipe.ingredient_measures:
        low = measure.value if measure.kind == "exact" else measure.minimum
        high = measure.value if measure.kind == "exact" else measure.maximum
        if low is None or high is None or measure.unit_id is None:
            continue
        key = (
            measure.ingredient_id.int,
            measure.unit_id.int,
            measure.package_size_id.int if measure.package_size_id is not None else None,
        )
        minimum, maximum = amounts.get(key, (0.0, 0.0))
        amounts[key] = (minimum + float(low / servings), maximum + float(high / servings))
    return {key: bounds for key, bounds in amounts.items() if bounds[0] > 0 and isfinite(bounds[1])}


@dataclass(frozen=True, slots=True)
class _Features:
    recipe: ContentRecipe
    ingredients: frozenset[int]
    ingredient_weight: float
    title_mask: int
    title_size: int
    amounts: dict[_MeasureKey, _Bounds]

    @classmethod
    def prepare(
        cls,
        recipe: ContentRecipe,
        policy: ContentPolicy,
        weights: dict[int, float],
        title_bits: dict[str, int],
    ) -> "_Features":
        # Keep computation local to a request. Cache each side's contribution
        # to the weighted union once, even when many pairs are disjoint.
        ingredients = frozenset(item.ingredient_id.int for item in recipe.ingredient_measures)
        tokens = set(_TITLE_TOKEN.findall(recipe.title.casefold()))
        return cls(
            recipe,
            ingredients,
            fsum(weights.get(i, 1.0) for i in ingredients) if weights else len(ingredients),
            sum(title_bits.get(token, 0) for token in tokens),
            len(tokens),
            _amounts(recipe) if policy.quantities else {},
        )


def _jaccard[T](left: frozenset[T], right: frozenset[T]) -> float:
    shared = len(left & right)
    return shared / (len(left) + len(right) - shared)


def _quantity_match(left: _Features, right: _Features) -> float | None:
    if left.amounts == right.amounts:
        return 1.0
    # Compare both ends of an interval without inventing an exact midpoint.
    values: list[float] = []
    for key, (low, high) in left.amounts.items():
        pair = right.amounts.get(key)
        if pair is not None:
            lower, upper = pair
            values.append(low / lower if low < lower else lower / low)
            values.append(high / upper if high < upper else upper / high)
    return fsum(values) / len(values) if values else None


def _family_similarity(left: ContentRecipe, right: ContentRecipe) -> float:
    if (
        left.recipe_id == right.recipe_id
        or left.base_recipe_version_id == right.recipe_version_id
        or right.base_recipe_version_id == left.recipe_version_id
    ):
        return 1.0
    return 0.5


def _match(
    left: _Features,
    right: _Features,
    policy: ContentPolicy,
    weights: dict[int, float],
    staples: frozenset[int],
    ingredient_reason: ContentReasonCode | None,
) -> tuple[float, ContentReasonCode | None]:
    """Give unavailable comparisons zero weight and measured disagreements zero value."""

    a, b = left.recipe, right.recipe
    total, denominator = 0.0, 0
    reason = None
    evidence = 0.0
    if left.ingredients and right.ingredients:
        shared = left.ingredients & right.ingredients
        denominator += 2
        if shared:
            if len(shared) == len(left.ingredients) == len(right.ingredients):
                total = 2.0
            else:
                overlap: float = len(shared)
                if weights:
                    overlap = (
                        weights[next(iter(shared))]
                        if len(shared) == 1
                        else fsum(weights[i] for i in shared)
                    )
                total = 2 * overlap / (left.ingredient_weight + right.ingredient_weight - overlap)
            if not shared.issubset(staples):
                evidence, reason = total, ingredient_reason
            if left.amounts and right.amounts:
                amount = _quantity_match(left, right)
                if amount is not None:
                    total += amount
                    denominator += 1
    if left.title_size and right.title_size:
        common = (left.title_mask & right.title_mask).bit_count()
        total += common / (left.title_size + right.title_size - common)
        denominator += 1
    if policy.actions and a.action_type_ids and b.action_type_ids:
        method = _jaccard(a.action_type_ids, b.action_type_ids)
        total += method
        denominator += 1
        if method > evidence:
            evidence, reason = method, "similar_method"
    if policy.categories and a.category_ids and b.category_ids:
        category = _jaccard(a.category_ids, b.category_ids)
        total += category
        denominator += 1
        if category > evidence:
            evidence, reason = category, "similar_category"
    if policy.relationships:
        denominator += 1
        if a.lineage_id.int == b.lineage_id.int:
            relation = _family_similarity(a, b)
            total += relation
            if relation > evidence:
                reason = "related_recipe"
    return (total / denominator if denominator else 0.0), reason


def _diverse(
    ranked: list[ContentPick], lineage: dict[UUID, UUID], limit: int
) -> tuple[ContentPick, ...]:
    """Take one per family, then fill only remaining slots with second choices."""

    counts: Counter[UUID] = Counter()
    primary: list[ContentPick] = []
    secondary: list[ContentPick] = []
    for pick in ranked:
        family = lineage[pick.recipe_version_id]
        counts[family] += 1
        if counts[family] == 1:
            primary.append(pick)
            if len(primary) == limit:
                break
        elif counts[family] == 2:
            secondary.append(pick)
    return tuple(primary + secondary[: limit - len(primary)])


def score_content(
    candidates: tuple[ContentRecipe, ...],
    history: tuple[ContentSignal, ...],
    limit: int,
    *,
    policy: ContentPolicy | None = None,
    personal_only: bool = False,
    staple_ingredient_ids: frozenset[UUID] = frozenset(),
) -> tuple[ContentPick, ...]:
    """Rank preselected current editions without consulting a database or fitting on history."""

    policy = policy or SERVING_POLICY
    if not 1 <= limit <= MAX_RECOMMENDATIONS:
        raise ValueError(f"limit must be between 1 and {MAX_RECOMMENDATIONS}")
    if len(history) > HISTORY_LIMIT:
        raise ValueError("signed history exceeds the source limit")
    seen = {signal.recipe.recipe_version_id for signal in history}
    if len(seen) != len(history):
        raise ValueError("signed history must have one row per exact edition")
    # Currentness is authoritative upstream. Never choose between competing editions.
    by_id = {row.recipe_version_id: row for row in candidates}
    stable_ids = {row.recipe_id for row in candidates}
    if len(by_id) != len(candidates) or len(stable_ids) != len(candidates):
        raise ValueError("candidates must be unique by version and stable recipe")

    pool = tuple(row for row in candidates if row.recipe_version_id not in seen)
    weights: dict[int, float] = {}
    if policy.frequency_weighted:
        counts = Counter(
            i for row in pool for i in {item.ingredient_id.int for item in row.ingredient_measures}
        )
        weights = {i: 1 / count for i, count in counts.items()}
    staples = frozenset(i.int for i in staple_ingredient_ids)
    # Only history words can intersect a candidate title. Encode those once
    # for cheap pairwise intersections, but count all words in the union.
    tokens = {
        token
        for signal in history
        for token in _TITLE_TOKEN.findall(signal.recipe.title.casefold())
    }
    title_bits = {token: 1 << index for index, token in enumerate(tokens)}
    sources = tuple(
        (
            _Features.prepare(signal.recipe, policy, weights, title_bits),
            strength,
            _ingredient_reason(signal),
        )
        for signal in sorted(history, key=lambda item: item.recipe.recipe_version_id)
        if (strength := signal_weight(signal, policy))
    )
    denominator = sum(abs(strength) for _, strength, _ in sources)
    picks: list[ContentPick] = []
    for candidate in pool:
        row = _Features.prepare(candidate, policy, weights, title_bits)
        terms: list[float] = []
        best = 0.0
        reason = None
        for source, strength, code in sources:
            similarity, evidence = _match(row, source, policy, weights, staples, code)
            contribution = strength * similarity
            terms.append(contribution)
            if evidence is not None and contribution > best:
                best, reason = contribution, evidence
        raw = fsum(terms) / denominator if denominator else 0.0
        score = Decimal(str(raw)).quantize(SCORE_QUANTUM, rounding=ROUND_HALF_UP)
        if score <= 0:
            reason = None
        if not personal_only or reason is not None:
            picks.append(ContentPick(candidate.recipe_version_id, score, reason))

    picks.sort(
        key=lambda pick: (
            -pick.score,
            by_id[pick.recipe_version_id].title.strip().casefold(),
            by_id[pick.recipe_version_id].title.strip(),
            pick.recipe_version_id,
        )
    )
    if policy.diversity:
        return _diverse(picks, {i: row.lineage_id for i, row in by_id.items()}, limit)
    return tuple(picks[:limit])
