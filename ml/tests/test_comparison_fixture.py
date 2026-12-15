from recipe_lab_evaluation.comparison_fixture import (
    DISH_NUMBERS,
    EXAMPLES,
    INGREDIENT_NAMES,
    SEED,
    comparison_snapshot,
)
from recipe_lab_evaluation.dataset import (
    V4_SNAPSHOT_SCHEMA_VERSION,
    parse_snapshot_json,
    snapshot_to_json,
)
from recipe_lab_evaluation.models.hybrid_v1 import HybridV1Model
from recipe_lab_evaluation.protocol import ModelTrainingData, derive_model_seed
from recipe_lab_evaluation.readiness import assess_readiness
from recipe_lab_evaluation.split import split_snapshot


def test_fixed_catalog_and_background_survive_the_full_readiness_gate() -> None:
    snapshot = comparison_snapshot()
    assert snapshot.schema_version == V4_SNAPSHOT_SCHEMA_VERSION
    assert snapshot.sha256 == "221fcfdae9347d88acf3aa05e9a22fc701b7719b7ca63af95fd7b9a1827259f7"
    assert parse_snapshot_json(snapshot_to_json(snapshot)) == snapshot
    assert {recipe.id for recipe in snapshot.recipes} == DISH_NUMBERS.keys()
    assert sorted(DISH_NUMBERS.values()) == list(range(1, 17))
    assert {i for r in snapshot.recipes for i in r.ingredient_ids} == INGREDIENT_NAMES.keys()
    report = assess_readiness(snapshot)
    assert report.status == "ready"
    assert len(report.checks) == 11 and all(check.passed for check in report.checks)


def test_featured_cooks_have_distinct_histories_and_unseen_holdouts() -> None:
    split = split_snapshot(comparison_snapshot())
    cases = {case.user_id: case for case in split.cases}
    assert len(cases) == 67
    titles = {recipe.id: recipe.title for recipe in split.recipes}
    for cook, count in zip(EXAMPLES, (0, 1, 5), strict=True):
        case = cases[cook.user_id]
        events = [event for event in split.training_events if event.user_id == cook.user_id]
        assert len(events) == count
        if cook.key == "one-save":
            assert events[0].saved_value is True
            assert titles[events[0].recipe_version_id] == "Basil Pesto Toast"
        history = {event.recipe_version_id for event in events}
        assert len(history) == count
        assert set(case.candidate_ids) == titles.keys() - history
        assert len(case.candidate_ids) > 4
        assert len(case.relevant_ids) == 1 and case.relevant_ids < set(case.candidate_ids)


def test_featured_top_fours_exercise_all_routes_and_change_the_order() -> None:
    split = split_snapshot(comparison_snapshot())
    training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
    model = HybridV1Model()
    fitted = model.fit(training, seed=derive_model_seed(SEED, model.metadata.model_id))
    cases = {case.user_id: case for case in split.cases}
    for cook in EXAMPLES:
        ids = cases[cook.user_id].candidate_ids
        picks = fitted.recommend(user_id=cook.user_id, candidate_ids=ids, limit=4)
        order = tuple(pick.recipe_version_id for pick in picks)
        routes = {pick.route for pick in picks}
        baseline = fitted.fallback.rank(user_id=cook.user_id, candidate_ids=ids, limit=4)
        if cook.key == "new":
            assert routes == {"fallback"}
            assert order == baseline
        elif cook.key == "one-save":
            assert routes == {"content_fallback"}
            assert order != baseline
        else:
            assert routes == {"hybrid", "content_fallback"}
            content = fitted.content.rank(user_id=cook.user_id, candidate_ids=ids, limit=4)
            # A supported collaborative contribution brings a different dish into view.
            assert any(
                pick.route == "hybrid" and pick.recipe_version_id not in (*baseline, *content)
                for pick in picks
            )
