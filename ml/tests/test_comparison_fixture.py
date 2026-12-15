import pytest

from recipe_lab_evaluation.comparison_fixture import (
    BACKGROUND_COOKS,
    DISH_NUMBERS,
    EXAMPLES,
    INGREDIENT_NAMES,
    STEPS,
    comparison_snapshot,
    replay_snapshot,
)
from recipe_lab_evaluation.dataset import (
    V4_SNAPSHOT_SCHEMA_VERSION,
    parse_snapshot_json,
    snapshot_to_json,
)
from recipe_lab_evaluation.readiness import assess_readiness
from recipe_lab_evaluation.split import split_snapshot


def test_fixed_catalog_and_background_survive_the_full_readiness_gate() -> None:
    snapshot = comparison_snapshot()
    assert snapshot.schema_version == V4_SNAPSHOT_SCHEMA_VERSION
    assert snapshot.sha256 == "9609925acd9e908f67706288ca9a5ee69bd682cbd7c25bffcc2a8ec8bf6ce7da"
    assert parse_snapshot_json(snapshot_to_json(snapshot)) == snapshot
    assert {recipe.id for recipe in snapshot.recipes} == DISH_NUMBERS.keys()
    assert sorted(DISH_NUMBERS.values()) == list(range(1, 49))
    assert {i for r in snapshot.recipes for i in r.ingredient_ids} == INGREDIENT_NAMES.keys()
    # No need to borrow history from the other scripted cooks to meet the thresholds.
    for data in (snapshot, replay_snapshot(snapshot, EXAMPLES[0], 0)):
        report = assess_readiness(data)
        assert report.status == "ready"
        assert len(report.checks) == 11 and all(check.passed for check in report.checks)


def test_timelines_reveal_one_action_at_a_time_over_a_fixed_background() -> None:
    snapshot = comparison_snapshot()
    scripted = {cook.user_id for cook in EXAMPLES}
    background = tuple(event for event in snapshot.events if event.user_id not in scripted)
    assert len({event.user_id for event in background}) == BACKGROUND_COOKS
    assert max(e.occurred_at for e in background if e.occurred_at < snapshot.cutoff) < min(
        e.occurred_at for e in snapshot.events if e.user_id in scripted
    )
    for cook in EXAMPLES:
        personal = [e for e in snapshot.events if e.user_id == cook.user_id]
        assert len(personal) == STEPS + 1
        assert personal[-1].saved_value and personal[-1].occurred_at >= snapshot.cutoff
        assert sum(bool(event.saved_value) for event in personal) == 8
        for step in range(STEPS + 1):
            frame = replay_snapshot(snapshot, cook, step)
            assert tuple(e for e in frame.events if e.user_id != cook.user_id) == background
            split = split_snapshot(frame)
            case = next(c for c in split.cases if c.user_id == cook.user_id)
            history = [e for e in split.training_events if e.user_id == cook.user_id]
            assert history == personal[:step]
            assert len(case.candidate_ids) == 48 - step
            assert set(case.candidate_ids) == DISH_NUMBERS.keys() - {
                event.recipe_version_id for event in history
            }
            assert case.relevant_ids == {personal[-1].recipe_version_id}
            assert case.relevant_ids < set(case.candidate_ids)


def test_replay_rejects_steps_outside_the_timeline() -> None:
    snapshot = comparison_snapshot()
    for step in (-1, STEPS + 1):
        with pytest.raises(ValueError, match="outside"):
            replay_snapshot(snapshot, EXAMPLES[0], step)
