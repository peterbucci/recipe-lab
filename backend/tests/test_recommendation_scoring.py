from decimal import Decimal
from uuid import UUID

import pytest

from app.services.recommendation_scoring import (
    BaselineCandidate,
    BaselineProfileEvent,
    BaselineProfileRating,
    BaselineScoringInput,
    BaselineSource,
    RecommendationIngredientMeasure,
    score_baseline_recommendations,
)

SALT = UUID(int=1)
CHICKEN = UUID(int=2)
PASTA = UUID(int=3)
SOURCE_ID = UUID(int=10)


def _candidate(number: int, *ingredients: UUID) -> BaselineCandidate:
    return BaselineCandidate(
        recipe_version_id=UUID(int=number),
        title="Test recipe",
        version_number=1,
        ingredient_measures=tuple(
            RecommendationIngredientMeasure(
                ingredient_id=ingredient_id, kind="qualitative", qualitative_value="unspecified"
            )
            for ingredient_id in ingredients
        ),
        rating_sum=0,
        rating_count=0,
        save_count=0,
        fork_count=0,
        view_count=0,
    )


@pytest.mark.parametrize(
    ("signal", "code", "score"),
    [
        ("save", "similar_saved", "0.365000"),
        ("rating", "similar_rated", "0.265000"),
        ("fork", "similar_adapted", "0.365000"),
        ("view", "similar_viewed", "0.215000"),
        ("none", None, "0.275000"),
    ],
)
def test_reason_requires_an_interaction_with_the_exact_source(
    signal: str, code: str | None, score: str
) -> None:
    data = BaselineScoringInput(
        candidates=(_candidate(11, CHICKEN, PASTA),),
        historical_sources=(BaselineSource(SOURCE_ID, frozenset({CHICKEN})),),
        saved_recipe_version_ids=frozenset({SOURCE_ID}) if signal == "save" else frozenset(),
        ratings=(BaselineProfileRating(SOURCE_ID, 4),) if signal == "rating" else (),
        events=(BaselineProfileEvent(SOURCE_ID, signal, None),)
        if signal in {"fork", "view"}
        else (),
    )
    result = score_baseline_recommendations(data, 4)
    assert [item.recipe_version_id for item in result.items] == [UUID(int=11)]
    assert result.items[0].score == Decimal(score)
    assert result.items[0].reason_code == code
    personal = score_baseline_recommendations(data, 4, personal_only=True)
    assert personal.items == (result.items if code else ())


def test_member_filter_precedes_limit_and_keeps_preview_scores_and_ties() -> None:
    data = BaselineScoringInput(
        candidates=(
            _candidate(13, CHICKEN, PASTA),
            _candidate(12, CHICKEN, PASTA),
            _candidate(11, SALT),
            _candidate(14, PASTA),
        ),
        historical_sources=(BaselineSource(SOURCE_ID, frozenset({SALT, CHICKEN})),),
        staple_ingredient_ids=frozenset({SALT}),
        saved_recipe_version_ids=frozenset({SOURCE_ID}),
        ratings=(),
        events=(),
    )
    preview = score_baseline_recommendations(data, 4)
    assert [(row.recipe_version_id.int, row.score, row.reason_code) for row in preview.items] == [
        (11, Decimal("0.365000"), None),
        (12, Decimal("0.298333"), "similar_saved"),
        (13, Decimal("0.298333"), "similar_saved"),
        (14, Decimal("0.165000"), None),
    ]
    assert preview.items[0].reason == "Similar ingredients to a recipe you saved."
    assert (
        preview.items[-1].reason == "A deterministic cold-start pick from the Recipe Lab catalog."
    )
    personal = score_baseline_recommendations(data, 1, personal_only=True)
    assert personal.items == (preview.items[1],)


def test_equal_strength_matches_keep_the_strongest_overlap_then_signal_order() -> None:
    saved = UUID(int=41)
    rated = UUID(int=42)
    viewed = UUID(int=43)
    data = BaselineScoringInput(
        candidates=(
            _candidate(51, CHICKEN, PASTA),
            _candidate(52, SALT, PASTA),
            _candidate(53, PASTA),
        ),
        historical_sources=(
            BaselineSource(saved, frozenset({SALT, PASTA})),
            BaselineSource(rated, frozenset({CHICKEN, PASTA})),
            BaselineSource(viewed, frozenset({SALT, PASTA})),
        ),
        saved_recipe_version_ids=frozenset({saved}),
        ratings=(BaselineProfileRating(rated, 5),),
        events=(BaselineProfileEvent(viewed, "view", None),),
    )
    result = score_baseline_recommendations(data, 4, personal_only=True)
    assert [(item.recipe_version_id.int, item.reason_code) for item in result.items] == [
        (51, "similar_rated"),
        (52, "similar_saved"),
        (53, "similar_saved"),
    ]
