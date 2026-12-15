from collections import Counter

from recipe_lab_evaluation.dataset import (
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    parse_snapshot_json,
    snapshot_to_json,
)
from recipe_lab_evaluation.split import split_snapshot
from recipe_lab_evaluation.view_fixtures import holdout_snapshot, validation_snapshots


def _check_cohort(snapshot: EvaluationSnapshot) -> None:
    assert snapshot.schema_version == V4_SNAPSHOT_SCHEMA_VERSION
    assert parse_snapshot_json(snapshot_to_json(snapshot)) == snapshot
    split = split_snapshot(snapshot)
    current = {row.recipe_version_id for row in snapshot.eligibility if row.recommendable}
    withheld = {row.recipe_version_id for row in snapshot.eligibility if not row.recommendable}
    families = {row.id: row.lineage_id for row in snapshot.recipes}
    historical = families.keys() - current
    assert len(current) == 48 and len(historical) == len(withheld) == 8
    assert withheld.isdisjoint(families)
    assert any(e.recipe_version_id in historical for e in split.training_events)
    assert split.counts.raw_relevant_items == split.counts.eligible_relevant_items == 96

    segments: Counter[str] = Counter()
    for case in split.cases:
        history = [e for e in split.training_events if e.user_id == case.user_id]
        kinds = {e.event_type for e in history}
        assert set(case.candidate_ids) == current - {e.recipe_version_id for e in history}
        assert case.relevant_ids <= set(case.candidate_ids)
        if not history:
            segments["new"] += 1
        elif kinds == {"view"}:
            segments["views"] += 1
            if len(case.candidate_ids) == 4:
                assert len({families[i] for i in case.candidate_ids}) == 1
                segments["family_limited"] += 1
        else:
            assert any(e.saved_value for e in history)
            if any(e.rating_value in (1, 2) for e in history):
                segments["conflicting_views" if "view" in kinds else "conflicting"] += 1
            else:
                segments["positive"] += 1
    assert segments == {
        "new": 20,
        "views": 20,
        "family_limited": 1,
        "positive": 20,
        "conflicting_views": 10,
        "conflicting": 10,
    }


def _check_disjoint(first: EvaluationSnapshot, second: EvaluationSnapshot) -> None:
    assert max(e.occurred_at for e in first.events) < min(e.occurred_at for e in second.events)
    assert {e.user_id for e in first.events}.isdisjoint(e.user_id for e in second.events)


def test_validation_history_groups_and_current_edition_eligibility() -> None:
    first, second = validation_snapshots()
    assert (first.sha256, second.sha256) == (
        "c7b58a1c887fba0c02f160c75e4d166a61d854dd3bc8135315c20eae5a491f4b",
        "bc33ec9c35a7e7dda713f27d370486f7ce646e118591687df3a04d4a92897a95",
    )
    _check_disjoint(first, second)
    for fold in (first, second):
        _check_cohort(fold)


def test_fresh_holdout_has_separate_profiles_and_later_events() -> None:
    final = holdout_snapshot()
    _check_cohort(final)
    for fold in validation_snapshots():
        _check_disjoint(fold, final)
