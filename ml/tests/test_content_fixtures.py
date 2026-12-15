from collections import defaultdict
from itertools import pairwise
from uuid import UUID

from recipe_lab_evaluation.content_fixtures import holdout_snapshot, validation_snapshots
from recipe_lab_evaluation.dataset import (
    V4_SNAPSHOT_SCHEMA_VERSION,
    parse_snapshot_json,
    snapshot_to_json,
)
from recipe_lab_evaluation.split import split_snapshot


def test_scripted_cohorts_are_frozen_disjoint_and_chronologically_separate() -> None:
    snapshots = (*validation_snapshots(), holdout_snapshot())
    assert [snapshot.sha256 for snapshot in snapshots] == [
        "f74efa99a899440d0e4d62f2b5368aaf582fe15b8645c30365be858fa014c0a3",
        "981d9bbd92543054e36ab7dca3701c63c18dd808a4d27361081e5587928361b6",
        "5c35d72b86cf76551ebcf459e7d1684be1e5ca7f3914ada39c72fc7b6c67e8c1",
    ]
    for earlier, later in pairwise(snapshots):
        assert max(event.occurred_at for event in earlier.events) < min(
            event.occurred_at for event in later.events
        )
    users: set[UUID] = set()
    events: set[UUID] = set()
    for snapshot in snapshots:
        assert snapshot.schema_version == V4_SNAPSHOT_SCHEMA_VERSION
        assert parse_snapshot_json(snapshot_to_json(snapshot)) == snapshot
        assert users.isdisjoint(event.user_id for event in snapshot.events)
        assert events.isdisjoint(event.id for event in snapshot.events)
        users.update(event.user_id for event in snapshot.events)
        events.update(event.id for event in snapshot.events)
        split = split_snapshot(snapshot)
        assert max(event.occurred_at for event in split.training_events) < snapshot.cutoff
        assert min(event.occurred_at for event in split.holdout_events) == snapshot.cutoff
        assert split.counts.eligible_relevant_items == split.counts.raw_relevant_items == 15


def test_each_window_exercises_history_segments_revisions_and_sparse_family_coverage() -> None:
    for snapshot in (*validation_snapshots(), holdout_snapshot()):
        split = split_snapshot(snapshot)
        recipes = {recipe.id: recipe for recipe in split.recipes}
        interactions: dict[UUID, set[UUID]] = defaultdict(set)
        for event in split.training_events:
            interactions[event.user_id].add(event.recipe_version_id)
            if event.related_recipe_version_id is not None:
                interactions[event.user_id].add(event.related_recipe_version_id)
        sizes = [len(interactions[case.user_id]) for case in split.cases]
        assert sizes.count(0) == 2
        assert sum(1 <= n <= 2 for n in sizes) == 5
        assert sum(n >= 3 for n in sizes) == 6
        assert any(e.saved_value is False for e in split.training_events)
        assert any(e.rating_value in (1, 2) for e in split.training_events)
        related = set()
        family_counts = set()
        revised = False
        for case in split.cases:
            history = interactions[case.user_id]
            known_families = {recipes[version].lineage_id for version in history}
            family_counts.add(len({recipes[v].lineage_id for v in case.candidate_ids}))
            assert len(case.candidate_ids) > 4
            if history:
                for target in case.relevant_ids:
                    recipe = recipes[target]
                    related.add(recipe.lineage_id in known_families)
                    if (
                        recipe.relation_kind == "revision"
                        and recipe.base_recipe_version_id in history
                    ):
                        revised = True
                        assert recipe.base_recipe_version_id not in case.candidate_ids
        assert related == {True, False}
        assert revised
        assert {1, 2} <= family_counts


def test_method_and_measure_cases_have_controlled_feature_differences() -> None:
    snapshot = validation_snapshots()[0]
    first, second = (recipe for recipe in snapshot.recipes if recipe.title == "Golden Potatoes")
    assert first.ingredient_measures == second.ingredient_measures
    assert first.servings == second.servings
    assert first.category_ids == second.category_ids
    assert first.action_type_ids != second.action_type_ids

    dishes = {recipe.title: recipe for recipe in snapshot.recipes}
    rice = dishes["Ginger Rice"]
    sesame = dishes["Sesame Rice"]
    amount = rice.ingredient_measures[0].quantity_min
    scaled = sesame.ingredient_measures[0].quantity_min
    assert amount and scaled and rice.servings and sesame.servings
    assert amount != scaled and amount / rice.servings == scaled / sesame.servings
    cup = dishes["Lime Rice"].ingredient_measures[0]
    assert cup.ingredient_id == rice.ingredient_measures[0].ingredient_id
    assert cup.measurement_unit_id != rice.ingredient_measures[0].measurement_unit_id
    assert dishes["Egg Fried Rice"].servings is None
