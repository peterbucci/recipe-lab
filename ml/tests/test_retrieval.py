from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from recipe_lab_evaluation.dataset import (
    EvaluationSnapshot,
    EventType,
    SnapshotEvent,
    SnapshotIngredientMeasure,
    SnapshotRecipe,
    create_snapshot,
)
from recipe_lab_evaluation.models.baseline_v1 import BaselineV1Model
from recipe_lab_evaluation.protocol import ModelTrainingData
from recipe_lab_evaluation.retrieval import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_PROFILE_LIMIT,
    RANK_LIMIT,
    SHORTLIST_POLICY,
    _profile_rows,
    replay_rankings,
)
from recipe_lab_evaluation.split import EvaluationSplit, split_snapshot

_START = datetime(2026, 1, 1, tzinfo=UTC)
_CUTOFF = _START + timedelta(days=1)


def _id(n: int) -> UUID:
    return UUID(int=n)


def _recipe(n: int, *ingredients: int) -> SnapshotRecipe:
    return SnapshotRecipe(
        id=_id(n),
        title=f"Dish {n:05}",
        version_number=1,
        created_at=_START,
        ingredient_measures=tuple(
            SnapshotIngredientMeasure(_id(i), "qualitative", None, None, None, None, "unspecified")
            for i in ingredients
        ),
    )


def _event(
    n: int, recipe: int, kind: EventType, value: int | None = None, *, user: int = 1
) -> SnapshotEvent:
    return SnapshotEvent(
        id=_id(n),
        user_id=_id(user),
        recipe_version_id=_id(recipe),
        occurred_at=_START + timedelta(seconds=n),
        event_type=kind,
        saved_value=bool(value) if kind == "save" else None,
        rating_value=value if kind == "rating" else None,
        related_recipe_version_id=_id(value) if kind == "fork" and value is not None else None,
    )


def _split(recipes: list[SnapshotRecipe], events: list[SnapshotEvent]) -> EvaluationSplit:
    # All candidate dishes are distinct and published before the cutoff. A single
    # holdout save produces a case for the first cook, regardless of history cap.
    return split_snapshot(
        create_snapshot(
            dataset_id="retrieval-test",
            cutoff=_CUTOFF,
            limitations=("synthetic",),
            recipes=tuple(recipes),
            events=(*events, _event(86400, 100, "save", 1)),
        )
    )


def test_full_population_matches_shared_ranker_and_ignores_holdout(
    synthetic_snapshot: EvaluationSnapshot,
) -> None:
    split = split_snapshot(synthetic_snapshot)
    fitted = BaselineV1Model().fit(
        ModelTrainingData(split.cutoff, split.recipes, split.training_events), seed=0
    )
    rankings = replay_rankings(split)
    assert rankings
    for case, ranking in zip(split.cases, rankings, strict=True):
        assert set(ranking.shortlist) == set(case.candidate_ids)
        assert (
            ranking.full
            == ranking.bounded
            == fitted.rank(
                user_id=case.user_id,
                candidate_ids=case.candidate_ids,
                limit=min(len(case.candidate_ids), RANK_LIMIT),
            )
        )
    changed = replace(
        split,
        recipes=tuple(reversed(split.recipes)),
        training_events=tuple(reversed(split.training_events)),
        holdout_events=(),
        cases=tuple(replace(case, relevant_ids=frozenset()) for case in split.cases),
    )
    assert replay_rankings(changed) == rankings


def test_ties_use_title_version_and_uuid_and_reject_duplicate_stable_candidates() -> None:
    recipes = [
        replace(_recipe(100, 1), title=" alpha "),
        replace(_recipe(101, 1), title="Alpha", version_number=2),
        replace(_recipe(102, 1), title="Alpha"),
        replace(_recipe(103, 1), title="Alpha"),
        replace(_recipe(104, 1), title="Zulu"),
    ]
    split = _split(recipes, [])
    (result,) = replay_rankings(split, candidate_limit=4)
    assert (
        result.shortlist == result.full == result.bounded == tuple(map(_id, (102, 103, 101, 100)))
    )
    duplicates = tuple(replace(row, recipe_id=_id(999)) for row in recipes)
    with pytest.raises(ValueError, match="stable recipe"):
        replay_rankings(replace(split, recipes=duplicates))


def test_profile_preserves_original_rating_time_and_prioritizes_current_signals() -> None:
    history = [
        _event(1, 1, "rating", 2),
        _event(2, 2, "rating", 5),
        _event(3, 1, "rating", 5),
        _event(4, 3, "rating", 4),
        _event(5, 4, "rating", 5),
        _event(6, 4, "rating", None),
        _event(7, 5, "save", 1),
        _event(8, 6, "save", 1),
        _event(9, 6, "save", 0),
        _event(10, 7, "fork", 8),
        _event(11, 9, "view"),
        _event(12, 10, "view"),
        _event(13, 9, "view"),
        _event(14, 11, "rating", 3),
    ]
    ordered = _profile_rows(history, 50)
    assert [row.recipe_version_id.int for row in ordered] == [5, 2, 1, 3, 7, 9, 10]
    assert ordered[2].rating_value == 5
    assert _profile_rows(history, 3) == ordered[:3]


def test_history_shares_budget_and_fork_child_costs_a_source_slot() -> None:
    recipes = [_recipe(1, 1), _recipe(2, 2), _recipe(3, 3)]
    recipes.extend(_recipe(i, 99) for i in range(100, 198))
    recipes.extend([_recipe(198, 3), _recipe(199, 2), _recipe(200, 1)])
    split = _split(
        recipes, [_event(1, 1, "save", 1), _event(2, 1, "fork", 2), _event(3, 3, "view")]
    )
    (one,) = replay_rankings(split, candidate_limit=52, profile_limit=1)
    (two,) = replay_rankings(split, candidate_limit=52, profile_limit=3)
    assert len(one.shortlist) == 51
    assert one.shortlist[0] == one.full[0] == _id(200)
    assert _id(199) not in one.shortlist
    assert len(two.shortlist) == 50
    assert two.shortlist[:2] == two.full[:2] == (_id(199), _id(200))
    for result in (one, two):
        assert set(result.shortlist).isdisjoint(map(_id, (1, 2, 3, 198)))
        assert set(result.bounded) <= set(result.shortlist)


def test_overlap_lane_uses_distinct_ingredients_and_global_fill_deduplicates() -> None:
    recipes = [_recipe(1, 1, 2), _recipe(100, 1, 2)]
    recipes.extend(_recipe(i, 1, 1) for i in range(101, 130))
    recipes.extend(_recipe(i, 1, 2) for i in range(130, 160))
    split = _split(recipes, [_event(1, 1, "save", 1)])
    (result,) = replay_rankings(split, candidate_limit=51)
    assert result.shortlist == tuple(map(_id, (100, *range(130, 154), *range(101, 126))))


def test_bounded_ranking_keeps_maxima_from_outside_shortlist() -> None:
    recipes = [_recipe(1, 1)]
    recipes.extend(_recipe(i, 1) for i in range(100, 125))
    recipes.extend(_recipe(i, 2) for i in range(125, 152))
    events = [_event(1, 1, "save", 1), _event(2, 100, "view", user=2)]
    events.extend(_event(i, 101, "save", 1, user=i) for i in (3, 4))
    events.extend(_event(i, i, "view", user=2) for i in range(125, 151))
    for user in range(10, 20):
        events.append(_event(user, 151, "save", 1, user=user))
        events.append(_event(user + 10, 151, "rating", 1, user=user))
    (result,) = replay_rankings(_split(recipes, events), candidate_limit=51)
    # Dish 151's ten saves set the denominator despite its low ratings. Using
    # only shortlisted support would incorrectly put 101's two saves above 100.
    assert _id(151) not in result.shortlist
    assert result.bounded[:2] == result.full[:2] == (_id(100), _id(101))


def test_default_bounds_can_miss_a_top_full_catalog_match() -> None:
    assert SHORTLIST_POLICY == "baseline-v1-shortlist-v1"
    assert (DEFAULT_CANDIDATE_LIMIT, DEFAULT_PROFILE_LIMIT, RANK_LIMIT) == (2000, 5000, 4)
    recipes = [_recipe(1, 1), _recipe(2100, 1)]
    recipes.extend(_recipe(i, 1, 2) for i in range(100, 2100))
    (result,) = replay_rankings(_split(recipes, [_event(1, 1, "save", 1)]))
    assert len(set(result.shortlist)) == 1999
    assert result.full[0] == _id(2100)
    assert _id(2100) not in result.shortlist
    assert result.bounded == tuple(map(_id, range(100, 104)))


def test_invalid_bounds_or_leaked_cutoff_data_fail_closed() -> None:
    split = _split([_recipe(100, 1)], [])
    with pytest.raises(ValueError, match="candidate_limit"):
        replay_rankings(split, candidate_limit=0)
    with pytest.raises(ValueError, match="profile_limit"):
        replay_rankings(split, profile_limit=-1)
    with pytest.raises(ValueError, match="strictly before"):
        replay_rankings(replace(split, training_events=split.holdout_events))
    future = replace(split.recipes[0], published_at=split.cutoff)
    with pytest.raises(ValueError, match="strictly before"):
        replay_rankings(replace(split, recipes=(future,)))
