from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest

from app.services.content_scoring import (
    HISTORY_LIMIT,
    ContentPolicy,
    ContentRecipe,
    ContentSignal,
    score_content,
    signal_weight,
)
from app.services.recommendation_scoring import RecommendationIngredientMeasure

RICE, BEANS, SALT = (UUID(int=i) for i in range(1, 4))
ROAST, FRY, SIDE, GRAM, CUP = (UUID(int=i) for i in range(11, 16))
PLAIN = ContentPolicy()


def _dish(number: int, title: str, *ingredients: UUID) -> ContentRecipe:
    return ContentRecipe(
        recipe_version_id=UUID(int=number),
        recipe_id=UUID(int=1000 + number),
        lineage_id=UUID(int=2000 + number),
        title=title,
        ingredient_measures=tuple(
            RecommendationIngredientMeasure(i, "qualitative", qualitative_value="unspecified")
            for i in ingredients
        ),
        category_ids=frozenset(),
        action_type_ids=frozenset(),
        servings=Decimal(2),
        base_recipe_version_id=None,
    )


def test_ingredient_title_ratio_and_evidence_are_independent_of_identifier_proximity() -> None:
    source = _dish(1, "GOHAN!", RICE)
    title = _dish(2, "gohan", BEANS)
    ingredient = _dish(999, "Sushi", RICE)
    picks = score_content(
        (title, ingredient), (ContentSignal(source, saved=True),), 2, policy=PLAIN
    )
    assert [(pick.recipe_version_id.int, pick.score, pick.reason_code) for pick in picks] == [
        (999, Decimal("0.666667"), "similar_saved"),
        (2, Decimal("0.333333"), None),
    ]


def test_title_overlap_counts_distinct_new_words_in_the_union() -> None:
    history = (ContentSignal(_dish(1, "Ginger ginger rice"), saved=True),)
    candidates = (_dish(2, "GINGER-lime lime"), _dish(3, "Coconut soup"))
    picks = score_content(candidates, history, 2, policy=PLAIN)
    assert [pick.score for pick in picks] == [Decimal("0.333333"), Decimal(0)]
    assert all(pick.reason_code is None for pick in picks)


def test_inverse_frequency_counts_each_unseen_eligible_recipe_once() -> None:
    source = _dish(1, "Bowl", RICE, BEANS)
    saved = ContentSignal(source, saved=True)
    pool = (
        _dish(2, "A", RICE, RICE),
        _dish(3, "B", BEANS),
        _dish(4, "C", RICE),
        source,
    )
    ordinary = score_content(pool, (saved,), 3, policy=PLAIN)
    weighted = score_content(pool, (saved,), 3, policy=ContentPolicy(frequency_weighted=True))
    assert [pick.recipe_version_id.int for pick in ordinary] == [2, 3, 4]
    assert [pick.recipe_version_id.int for pick in weighted] == [3, 2, 4]
    assert [pick.score for pick in weighted] == [
        Decimal("0.444444"),
        Decimal("0.222222"),
        Decimal("0.222222"),
    ]


def test_roasting_and_frying_and_category_can_supply_separate_evidence() -> None:
    source = replace(
        _dish(1, "Dinner", BEANS),
        category_ids=frozenset({SIDE}),
        action_type_ids=frozenset({ROAST}),
    )
    history = (ContentSignal(source, saved=True),)
    fried = replace(_dish(2, "Fried", RICE), action_type_ids=frozenset({FRY}))
    roasted = replace(_dish(3, "Roasted", RICE), action_type_ids=frozenset({ROAST}))
    side = replace(_dish(4, "Salad", RICE), category_ids=frozenset({SIDE}))
    candidates = (fried, roasted, side)
    assert not score_content(candidates, history, 3, policy=PLAIN, personal_only=True)
    action = score_content(
        candidates, history, 3, policy=ContentPolicy(actions=True), personal_only=True
    )
    assert len(action) == 1
    assert action[0].recipe_version_id == roasted.recipe_version_id
    assert action[0].reason_code == "similar_method"
    category = score_content(
        candidates, history, 3, policy=ContentPolicy(categories=True), personal_only=True
    )
    assert len(category) == 1
    assert category[0].recipe_version_id == side.recipe_version_id
    assert category[0].reason_code == "similar_category"
    combined = score_content(
        candidates, history, 3, policy=ContentPolicy(categories=True, actions=True)
    )
    assert [pick.score for pick in combined] == [Decimal("0.25"), Decimal("0.25"), Decimal(0)]


def test_quantities_compare_only_matching_ids_and_yields_and_sum_repeated_amounts() -> None:
    portion = RecommendationIngredientMeasure(RICE, "exact", value=Decimal(50), unit_id=GRAM)
    source = replace(_dish(1, "Rice"), ingredient_measures=(portion, portion))
    half = replace(_dish(2, "Rice"), ingredient_measures=(portion,))
    same = replace(
        half, recipe_version_id=UUID(int=3), recipe_id=UUID(int=1003), servings=Decimal(1)
    )
    ranged = replace(
        _dish(4, "Rice"),
        ingredient_measures=(
            RecommendationIngredientMeasure(
                RICE, "range", minimum=Decimal(50), maximum=Decimal(100), unit_id=GRAM
            ),
        ),
    )
    policy = ContentPolicy(quantities=True)
    history = (ContentSignal(source, saved=True),)
    ranked = score_content((half, ranged, same), history, 3, policy=policy)
    assert [(pick.recipe_version_id.int, pick.score) for pick in ranked] == [
        (3, Decimal("1")),
        (4, Decimal("0.9375")),
        (2, Decimal("0.875")),
    ]
    for unknown in (
        replace(half, servings=None),
        replace(half, ingredient_measures=(replace(portion, unit_id=CUP),)),
        replace(half, ingredient_measures=(replace(portion, package_size_id=UUID(int=41)),)),
        _dish(2, "Rice", RICE),
    ):
        assert score_content((unknown,), history, 1, policy=policy) == score_content(
            (unknown,), history, 1, policy=PLAIN
        )


def test_relationships_use_exact_parent_or_stable_identity_before_family() -> None:
    source = _dish(1, "Original", RICE)
    later = replace(
        _dish(2, "Update", BEANS), recipe_id=source.recipe_id, lineage_id=source.lineage_id
    )
    child = replace(
        _dish(3, "Child", BEANS),
        lineage_id=source.lineage_id,
        base_recipe_version_id=source.recipe_version_id,
    )
    cousin = replace(_dish(4, "Cousin", BEANS), lineage_id=source.lineage_id)
    not_related = _dish(5, "Unrelated", BEANS)
    history = (ContentSignal(source, rating=5),)
    candidates = (later, not_related, child, cousin)
    assert not score_content(candidates, history, 4, policy=PLAIN, personal_only=True)
    results = score_content(
        candidates, history, 4, policy=ContentPolicy(relationships=True), personal_only=True
    )
    assert [(row.recipe_version_id.int, row.score) for row in results] == [
        (3, Decimal("0.25")),
        (2, Decimal("0.25")),
        (4, Decimal("0.125")),
    ]
    assert all(row.reason_code == "related_recipe" for row in results)


@pytest.mark.parametrize(
    ("signal", "weight", "reason"),
    [
        (ContentSignal(_dish(1, "A", RICE), saved=True), 3, "similar_saved"),
        (ContentSignal(_dish(1, "A", RICE), viewed=True), 1, "similar_viewed"),
        (ContentSignal(_dish(1, "A", RICE), rating=4), 2, "similar_rated"),
        (ContentSignal(_dish(1, "A", RICE), adaptations=2), 8, "similar_adapted"),
        (ContentSignal(_dish(1, "A", RICE), saved=False), -3, None),
        (ContentSignal(_dish(1, "A", RICE), rating=2), -2, None),
        (ContentSignal(_dish(1, "A", RICE), rating=1, saved=True, viewed=True), 0, None),
    ],
)
def test_signed_sources_require_positive_net_evidence(
    signal: ContentSignal, weight: int, reason: str | None
) -> None:
    assert signal_weight(signal, PLAIN) == weight
    pair = (_dish(2, "A", RICE),)
    pick = score_content(pair, (signal,), 1, policy=PLAIN)[0]
    assert pick.reason_code == reason
    assert pick.score == (1 if weight > 0 else -1 if weight < 0 else 0)
    assert bool(score_content(pair, (signal,), 1, policy=PLAIN, personal_only=True)) == bool(reason)


def test_unsave_and_view_options_change_the_signed_profile() -> None:
    source = _dish(1, "A", RICE)
    unsaved = ContentSignal(source, saved=False, viewed=True)
    assert signal_weight(unsaved, PLAIN) == -2
    assert signal_weight(unsaved, ContentPolicy(neutral_unsaves=True)) == 1
    assert signal_weight(unsaved, ContentPolicy(neutral_unsaves=True, view_weight=0)) == 0
    history = (ContentSignal(source, saved=True), ContentSignal(_dish(2, "A", RICE), rating=1))
    candidate = _dish(3, "A", RICE)
    assert score_content((candidate,), history, 1, policy=PLAIN)[0].score == Decimal("-0.142857")
    assert not score_content((candidate,), history, 1, policy=PLAIN, personal_only=True)


def test_staples_and_titles_alone_never_justify_a_member_explanation() -> None:
    history = (ContentSignal(_dish(1, "Rice", RICE, SALT), saved=True),)
    pool = (_dish(2, "Rice", SALT), _dish(3, "Dumpling", RICE))
    results = score_content(
        pool, history, 1, policy=PLAIN, personal_only=True, staple_ingredient_ids=frozenset({SALT})
    )
    assert [row.recipe_version_id.int for row in results] == [3]


def test_family_limit_relaxes_only_to_fill_slots_and_never_exceeds_two() -> None:
    family = UUID(int=90)
    siblings = tuple(replace(_dish(i, "A"), lineage_id=family) for i in (3, 1, 2))
    pool = (*siblings, _dish(4, "B"), _dish(5, "C"))
    policy = ContentPolicy(diversity=True)
    assert not score_content(pool, (), 3, policy=policy, personal_only=True)
    assert [row.recipe_version_id.int for row in score_content(pool, (), 3, policy=PLAIN)] == [
        1,
        2,
        3,
    ]
    assert [row.recipe_version_id.int for row in score_content(pool, (), 3, policy=policy)] == [
        1,
        4,
        5,
    ]
    sparse = score_content(pool, (), 5, policy=policy)
    assert [row.recipe_version_id.int for row in sparse] == [1, 4, 5, 2]
    assert sparse == score_content(pool[::-1], (), 5, policy=policy)


def test_refuse_ambiguous_current_editions_and_unbounded_or_duplicate_history() -> None:
    source = _dish(1, "A")
    later = replace(source, recipe_version_id=UUID(int=2))
    with pytest.raises(ValueError, match="stable recipe"):
        score_content((source, later), (), 2)
    signal = ContentSignal(source, saved=True)
    with pytest.raises(ValueError, match="one row"):
        score_content((later,), (signal, signal), 1)
    with pytest.raises(ValueError, match="source limit"):
        score_content((later,), (signal,) * (HISTORY_LIMIT + 1), 1)
