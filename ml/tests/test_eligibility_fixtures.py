from collections import Counter

from recipe_lab_evaluation.dataset import parse_snapshot_json, snapshot_to_json
from recipe_lab_evaluation.eligibility_fixtures import eligibility_fixture
from recipe_lab_evaluation.retrieval import DEFAULT_CANDIDATE_LIMIT, replay_rankings
from recipe_lab_evaluation.split import split_snapshot


def test_fixed_catalog_keeps_readable_history_separate_from_current_candidates() -> None:
    snapshot = eligibility_fixture()
    assert snapshot.sha256 == "3ff7182b1a1deacf0b28f93ef39d6e3855b40fc5b74a453f49cc26ea257dc609"
    assert parse_snapshot_json(snapshot_to_json(snapshot)) == snapshot
    split = split_snapshot(snapshot)
    assert sorted(len(case.candidate_ids) for case in split.cases) == [16, 17, 18, 18]
    history_sizes = Counter(event.user_id for event in split.training_events)
    assert sorted(history_sizes.values()) == [1, 1, 3, 4]
    unavailable = {row.recipe_id for row in snapshot.eligibility if not row.recommendable}
    assert len(unavailable) == 4
    historical = {recipe.id for recipe in snapshot.recipes if recipe.recipe_id in unavailable}
    # Hidden and withdrawn current editions retain an earlier, readable edition each.
    # Erased and incomplete histories supply no features at all.
    assert len(historical) == 2
    assert len({row.recipe_id for row in snapshot.recipes if row.id in historical}) == 2
    assert historical <= {recipe.id for recipe in split.recipes}
    assert all(historical.isdisjoint(case.candidate_ids) for case in split.cases)
    assert not {
        row.recipe_version_id for row in snapshot.eligibility if not row.recommendable
    }.intersection(recipe.id for recipe in snapshot.recipes)


def test_fixed_cooks_credit_the_holdout_correction_only_at_stable_recipe_level() -> None:
    snapshot = eligibility_fixture()
    exact = split_snapshot(snapshot)
    stable = split_snapshot(snapshot, relevance="stable_recipe")
    titles = {recipe.id: recipe.title for recipe in exact.recipes}
    assert exact.training_events == stable.training_events
    assert any(event.occurred_at == snapshot.cutoff for event in exact.holdout_events)
    assert [case.candidate_ids for case in exact.cases] == [
        case.candidate_ids for case in stable.cases
    ]
    # Views, the reversed save and the downgraded rating do not earn credit.
    expected = {
        "Zesty Ginger Rice",
        "Miso Rice Porridge",
        "Spinach Soba",
        "Lemon Chickpea Soup",
        "Squash Mash",
    }
    assert exact.counts.eligible_relevant_items == 5
    assert stable.counts.eligible_relevant_items == 6
    assert {titles[key] for case in exact.cases for key in case.relevant_ids} == expected
    assert {titles[key] for case in stable.cases for key in case.relevant_ids} == expected | {
        "Cucumber Soba"
    }


def test_stress_fixture_exposes_a_retrieval_miss_on_the_same_profiles_and_labels() -> None:
    small = eligibility_fixture()
    stress = eligibility_fixture(stress=True)
    assert stress.sha256 == "6c9d59bf172c20f95b9cdfedacfb5029f8a7e4ef58621f8d0776d9e4a0e8b8c7"
    assert small.events == stress.events
    split = split_snapshot(stress)
    assert all(len(case.candidate_ids) > DEFAULT_CANDIDATE_LIMIT for case in split.cases)
    target = next(recipe.id for recipe in split.recipes if recipe.title == "Zesty Ginger Rice")
    cook = next(case.user_id for case in split.cases if target in case.relevant_ids)
    result = next(ranking for ranking in replay_rankings(split) if ranking.user_id == cook)
    assert result.full[0] == target
    assert target not in result.shortlist
    assert target not in result.bounded
