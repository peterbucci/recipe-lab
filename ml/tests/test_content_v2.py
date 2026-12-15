import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from app.services.content_scoring import (
    ContentPolicy,
    ContentRecipe,
    ContentSignal,
    score_content,
)
from app.services.recommendation_scoring import RecommendationIngredientMeasure

from recipe_lab_evaluation.dataset import (
    EvaluationSnapshot,
    SnapshotIngredientMeasure,
    SnapshotValidationError,
    parse_snapshot_json,
    snapshot_to_json,
    validate_snapshot,
)
from recipe_lab_evaluation.eligibility_fixtures import eligibility_fixture
from recipe_lab_evaluation.models.content_v2 import content_inputs, rank_content
from recipe_lab_evaluation.split import split_snapshot


def test_v4_yield_uses_positive_decimal_strings_and_legacy_catalogs_stay_unchanged(
    synthetic_snapshot: EvaluationSnapshot,
) -> None:
    snapshot = eligibility_fixture()
    document = json.loads(snapshot_to_json(snapshot))
    assert all("servings" not in row for row in document["recipes"])
    first = document["recipes"][0]
    first["servings"] = "2.50"
    with_yield = parse_snapshot_json(json.dumps(document))
    assert with_yield.recipes[0].servings == Decimal("2.50")
    assert json.loads(snapshot_to_json(with_yield))["recipes"][0]["servings"] == "2.5"
    assert with_yield.sha256 != snapshot.sha256
    first["servings"] = None
    assert parse_snapshot_json(json.dumps(document)) == snapshot
    for invalid in ("0", "-1", "NaN", "Infinity", 3, True):
        first["servings"] = invalid
        with pytest.raises(SnapshotValidationError, match="servings"):
            parse_snapshot_json(json.dumps(document))

    old = json.loads(snapshot_to_json(synthetic_snapshot))
    old["recipes"][0]["servings"] = "1"
    with pytest.raises(SnapshotValidationError, match="unexpected"):
        parse_snapshot_json(json.dumps(old))


def test_adapter_matches_backend_on_known_yields_methods_and_exact_versions() -> None:
    snapshot = eligibility_fixture()
    cook = next(event.user_id for event in snapshot.events if event.occurred_at == snapshot.cutoff)
    events = tuple(event for event in snapshot.events if event.user_id == cook)
    versions = {event.recipe_version_id for event in events if event.event_type != "view"}
    rows = sorted(
        (row for row in snapshot.recipes if row.id in versions), key=lambda row: row.title
    )
    assert [row.title for row in rows] == [
        "Miso Rice Porridge",
        "Steamed Ginger Rice",
        "Zesty Ginger Rice",
    ]
    ingredient, grams, roast, fry, side = (UUID(int=i) for i in range(1, 6))
    features = []
    live = []
    for row, count, method in zip(rows, (2, 4, 1), (fry, roast, roast), strict=True):
        assert row.recipe_id and row.lineage_id
        quantity = Decimal(50 * count)
        features.append(
            replace(
                row,
                title="Rice",
                ingredient_measures=(
                    SnapshotIngredientMeasure(
                        ingredient, "exact", quantity, None, grams, None, None
                    ),
                ),
                servings=Decimal(count),
                action_type_ids=(method,),
                category_ids=(side,),
            )
        )
        live.append(
            ContentRecipe(
                recipe_version_id=row.id,
                recipe_id=row.recipe_id,
                lineage_id=row.lineage_id,
                title="Rice",
                ingredient_measures=(
                    RecommendationIngredientMeasure(
                        ingredient, "exact", value=quantity, unit_id=grams
                    ),
                ),
                servings=Decimal(count),
                category_ids=frozenset({side}),
                action_type_ids=frozenset({method}),
                base_recipe_version_id=None,
            )
        )
    snapshot = validate_snapshot(
        replace(
            snapshot,
            recipes=tuple(features),
            eligibility=tuple(r for r in snapshot.eligibility if r.recipe_version_id in versions),
            events=tuple(e for e in events if e.recipe_version_id in versions),
        )
    )
    split = split_snapshot(snapshot)
    (case,) = split.cases
    fried, saved, roasted = live
    candidates, history = content_inputs(split, case)
    assert set(candidates) == {fried, roasted}
    assert history == (ContentSignal(saved, saved=True),)
    policy = ContentPolicy(
        frequency_weighted=True,
        categories=True,
        actions=True,
        quantities=True,
        relationships=True,
        neutral_unsaves=True,
        diversity=True,
        view_weight=0,
    )
    staples = frozenset({ingredient})
    direct = score_content(
        (fried, roasted),
        (ContentSignal(saved, saved=True),),
        4,
        policy=policy,
        personal_only=True,
        staple_ingredient_ids=staples,
    )
    result = rank_content(split, case, policy, personal_only=True, staple_ingredient_ids=staples)
    assert result == direct
    assert result[0].recipe_version_id == roasted.recipe_version_id
    assert result[0].score > result[1].score
    assert result[0].reason_code == "similar_method"
    assert result[1].reason_code == "similar_category"


def test_signed_history_keeps_low_ratings_and_reversals_in_serving_priority_order() -> None:
    snapshot = eligibility_fixture()
    low = next(e for e in snapshot.events if e.rating_value == 1)
    split = split_snapshot(snapshot)
    case = next(c for c in split.cases if c.user_id == low.user_id)
    _, history = content_inputs(split, case)
    assert [(s.rating, s.saved) for s in history] == [(1, None), (None, True), (None, False)]
    assert history[0].recipe.recipe_version_id == low.recipe_version_id
    assert content_inputs(split, case, history_limit=1)[1] == history[:1]
    assert content_inputs(split, case, history_limit=0)[1] == ()

    clear = replace(
        low, id=UUID(int=1), rating_value=None, occurred_at=low.occurred_at + timedelta(hours=1)
    )
    changed = validate_snapshot(replace(snapshot, events=(*snapshot.events, clear)))
    cleared = split_snapshot(parse_snapshot_json(snapshot_to_json(changed)))
    same = next(c for c in cleared.cases if c.user_id == case.user_id)
    assert content_inputs(cleared, same)[1] == history[1:]
    assert low.recipe_version_id not in same.candidate_ids


def test_history_attaches_both_sides_of_a_fork_once_and_does_not_transfer_saves() -> None:
    snapshot = eligibility_fixture()
    fork = next(
        e for e in snapshot.events if e.event_type == "fork" and e.occurred_at < snapshot.cutoff
    )
    split = split_snapshot(snapshot)
    case = next(c for c in split.cases if c.user_id == fork.user_id)
    duplicated = replace(split, training_events=(*split.training_events, fork))
    candidates, history = content_inputs(duplicated, case)
    assert [(s.saved, s.adaptations, s.viewed) for s in history] == [
        (True, 0, False),
        (None, 1, False),
        (None, 1, False),
        (None, 0, True),
    ]
    assert {s.recipe.recipe_version_id for s in history if s.adaptations} == {
        fork.recipe_version_id,
        fork.related_recipe_version_id,
    }
    original = history[0].recipe
    correction = next(row for row in candidates if row.recipe_id == original.recipe_id)
    assert correction.base_recipe_version_id == original.recipe_version_id
    assert all(s.recipe.recipe_version_id != correction.recipe_version_id for s in history)


def test_adapter_never_uses_labels_or_post_cutoff_features() -> None:
    snapshot = eligibility_fixture()
    split = split_snapshot(snapshot)
    case = split.cases[0]
    selected = content_inputs(split, case)
    assert (
        content_inputs(
            replace(split, holdout_events=(), training_events=split.training_events[::-1]),
            replace(case, relevant_ids=frozenset()),
        )
        == selected
    )
    future = next(row for row in snapshot.recipes if row.created_at > split.cutoff)
    with pytest.raises(ValueError, match="before the cutoff"):
        content_inputs(replace(split, recipes=(*split.recipes, future)), case)
    held_out = next(e for e in split.holdout_events if e.user_id == case.user_id)
    with pytest.raises(ValueError, match="before the cutoff"):
        content_inputs(replace(split, training_events=(*split.training_events, held_out)), case)
