from dataclasses import replace

import pytest
from app.services.content_scoring import SERVING_POLICY

from recipe_lab_evaluation.content_fixtures import validation_snapshots
from recipe_lab_evaluation.models.content_v2 import rank_content
from recipe_lab_evaluation.retrieval import replay_rankings
from recipe_lab_evaluation.split import split_snapshot
from recipe_lab_evaluation.view_rankings import Shelf, rank_window


def test_rankings_reproduce_the_personal_scorers_and_do_not_use_outcomes() -> None:
    assert SERVING_POLICY.view_weight == 0
    for snapshot in validation_snapshots():
        split = split_snapshot(snapshot)
        results = rank_window(split)
        assert results == rank_window(
            replace(
                split,
                holdout_events=(),
                cases=tuple(replace(case, relevant_ids=frozenset()) for case in split.cases),
            )
        )
        for row in replay_rankings(split, personal_only=True):
            assert results["baseline-v1"][row.user_id].ids == row.full
        for case in split.cases:
            user = case.user_id
            for name, policy in (
                ("ignore_views", SERVING_POLICY),
                ("weak_views", replace(SERVING_POLICY, view_weight=1)),
            ):
                picks = rank_content(split, case, policy, personal_only=True)
                assert all(item.reason_code and item.score > 0 for item in picks)
                assert results[name][user].ids == tuple(pick.recipe_version_id for pick in picks)
            kinds = {e.event_type for e in split.training_events if e.user_id == user}
            expected = "weak_views" if kinds == {"view"} else "ignore_views"
            assert results["view_only_fallback"][user] == results[expected][user]


def test_negative_feedback_never_opens_the_view_only_fallback() -> None:
    split = split_snapshot(validation_snapshots()[0])
    user = next(event.user_id for event in split.training_events if event.rating_value == 1)
    results = rank_window(split)
    # The view of Lemon Cake would fill three more slots if counted with a
    # saved soup and a one-star rating on a very similar soup.
    ignore = results["ignore_views"][user]
    assert ignore.nonpositive == 3
    assert len(results["weak_views"][user].ids) == 4
    assert results["view_only_fallback"][user] == ignore


def test_a_cleared_rating_still_disqualifies_a_views_only_history() -> None:
    split = split_snapshot(validation_snapshots()[0])
    event = next(e for e in split.training_events if e.rating_value == 1)
    view = next(
        e for e in split.training_events if e.user_id == event.user_id and e.event_type == "view"
    )
    cleared = replace(event, rating_value=None)
    split = replace(split, training_events=(cleared, view))
    results = rank_window(split)
    assert results["weak_views"][view.user_id].ids
    assert results["view_only_fallback"][view.user_id] == Shelf((), abstained=4)


def test_missing_slots_distinguish_exhaustion_scores_and_title_only_matches() -> None:
    split = split_snapshot(validation_snapshots()[0])
    dishes = {recipe.title: recipe.id for recipe in split.recipes}
    source = next(e for e in split.training_events if e.recipe_version_id == dishes["Ginger Rice"])
    cake, soup = dishes["Lemon Cake"], dishes["Pea Soup"]
    case = next(case for case in split.cases if case.user_id == source.user_id)
    # The cake shares a title word with Ginger Rice, but no ingredient, action,
    # category or family. The soup shares nothing at all.
    split = replace(
        split,
        training_events=(source,),
        recipes=tuple(
            replace(row, title="Ginger Cake") if row.id == cake else row for row in split.recipes
        ),
        cases=(replace(case, candidate_ids=(cake, soup), relevant_ids=frozenset({cake})),),
    )
    results = rank_window(split)
    assert results["ignore_views"][source.user_id] == Shelf(
        (), exhausted=2, nonpositive=1, unexplained=1
    )
    assert results["baseline-v1"][source.user_id] == Shelf((), exhausted=2, unexplained=2)


def test_family_cap_leaves_two_slots_empty_even_when_all_five_choices_match() -> None:
    split = split_snapshot(validation_snapshots()[0])
    user = next(case.user_id for case in split.cases if len(case.candidate_ids) == 5)
    results = rank_window(split)
    assert results["ignore_views"][user] == Shelf((), abstained=4)
    fallback = results["view_only_fallback"][user]
    assert len(fallback.ids) == fallback.family_limited == 2
    assert len(results["baseline-v1"][user].ids) == 4


def test_rejects_a_future_event_even_if_its_author_is_outside_the_segment() -> None:
    split = split_snapshot(validation_snapshots()[0])
    with pytest.raises(ValueError, match="precede the cutoff"):
        rank_window(replace(split, cases=(), training_events=split.holdout_events))
