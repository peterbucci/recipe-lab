import json
from dataclasses import replace
from unittest.mock import patch
from uuid import UUID

import pytest

from recipe_lab_evaluation import comparison, runner
from recipe_lab_evaluation.comparison_fixture import (
    BACKGROUND_COOKS,
    DISH_NUMBERS,
    EXAMPLES,
    SEED,
    STEPS,
    comparison_snapshot,
    replay_snapshot,
)
from recipe_lab_evaluation.dataset import validate_snapshot
from recipe_lab_evaluation.metrics import calculate_metrics
from recipe_lab_evaluation.models.baseline_v1 import BaselineV1Model
from recipe_lab_evaluation.models.collaborative_v1 import (
    MIN_PROFILE_SIGNAL_ITEMS,
    CollaborativeV1Model,
)
from recipe_lab_evaluation.models.content_based_v1 import ContentBasedV1Model
from recipe_lab_evaluation.models.hybrid_v1 import HybridV1Model
from recipe_lab_evaluation.protocol import EvaluationModel, ModelTrainingData, derive_model_seed
from recipe_lab_evaluation.split import split_snapshot


@pytest.fixture(scope="module")
def data() -> comparison.ComparisonData:
    return comparison.comparison_data()


def test_published_final_positions_match_the_evaluator(data: comparison.ComparisonData) -> None:
    snapshot = comparison_snapshot()
    assert data["digest"] == snapshot.sha256
    assert data["catalog_size"] == len(snapshot.recipes)
    assert data["background_cooks"] == BACKGROUND_COOKS
    cook = EXAMPLES[-1]
    replay = replay_snapshot(snapshot, cook, STEPS)
    # The runner publishes only aggregate metrics. Observe full rankings on one
    # replay, then test all individual turns below without re-scoring the cohort.
    with patch.object(runner, "calculate_metrics", wraps=calculate_metrics) as metrics:
        report = runner.evaluate(
            replay,
            (ContentBasedV1Model(), CollaborativeV1Model(), HybridV1Model()),
            runner.EvaluationConfig(seed=SEED, ks=(len(snapshot.recipes),)),
        )
    assert report.status == "complete"
    assert data["seed"] == report.seed
    assert data["cutoff"] == report.cutoff.isoformat().replace("+00:00", "Z")
    assert [m["id"] for m in data["models"]] == [
        "baseline-v1",
        "content-v1",
        "collaborative-v1",
        "hybrid-v1",
    ]
    assert {m["id"]: m["version"] for m in data["models"]} == {
        model.model_id: model.version for model in report.models
    }
    orders: dict[str, tuple[UUID, ...]] = {
        model.model_id: call.kwargs["rankings"][cook.user_id]
        for model, call in zip(report.models, metrics.call_args_list, strict=True)
    }
    profile = data["profiles"][-1]
    (outcome,) = (
        e.recipe_version_id
        for e in replay.events
        if e.user_id == cook.user_id and e.occurred_at >= replay.cutoff
    )
    for index, model in enumerate(data["models"]):
        ranking = orders[model["id"]]
        cards = profile["steps"][-1]["rankings"][index]
        assert [card["dish"] for card in cards] == [DISH_NUMBERS[key] for key in ranking[:4]]
        assert profile["later_save"]["positions"][index] == ranking.index(outcome) + 1


def test_each_turn_uses_only_the_cooks_prefix_and_tracks_full_ranks(
    data: comparison.ComparisonData,
) -> None:
    # Construct training and candidates independently of the demo's replay helper.
    split = split_snapshot(comparison_snapshot())
    models: tuple[EvaluationModel, ...] = (
        BaselineV1Model(),
        ContentBasedV1Model(),
        CollaborativeV1Model(),
        HybridV1Model(),
    )
    titles = {r.id: r.title for r in split.recipes}
    scripted = {cook.user_id for cook in EXAMPLES}
    background = tuple(e for e in split.training_events if e.user_id not in scripted)
    for cook, profile in zip(EXAMPLES, data["profiles"], strict=True):
        assert (profile["key"], profile["name"]) == (cook.key, cook.name)
        history = tuple(e for e in split.training_events if e.user_id == cook.user_id)
        (holdout,) = (e for e in split.holdout_events if e.user_id == cook.user_id)
        steps = profile["steps"]
        assert len(steps) == STEPS + 1
        assert steps[0]["action"] is None
        previous: list[tuple[UUID, ...]] = []
        for i, step in enumerate(steps):
            seen = {event.recipe_version_id for event in history[:i]}
            pool = tuple(key for key in titles if key not in seen)
            assert step["candidate_count"] == len(pool) > 4
            training = ModelTrainingData(split.cutoff, split.recipes, background + history[:i])
            orders = [
                model.fit(training, seed=derive_model_seed(SEED, model.metadata.model_id)).rank(
                    user_id=cook.user_id, candidate_ids=pool, limit=len(pool)
                )
                for model in models
            ]
            assert len(step["rankings"]) == len(models)
            for index, cards in enumerate(step["rankings"]):
                for dish, card in zip(orders[index][:4], cards, strict=True):
                    assert card["title"] == titles[dish]
                    assert card["dish"] == DISH_NUMBERS[dish]
                    assert card["positions"] == [order.index(dish) + 1 for order in orders]
                    old = previous[index].index(dish) + 1 if i else None
                    assert card["previous"] == old
                    assert card["reason"]
            # A save or rating is compared with the prior rankings, when the
            # recipe was still eligible and the model had not seen the action.
            action = steps[i + 1]["action"] if i < STEPS else profile["later_save"]
            event = history[i] if i < STEPS else holdout
            dish = event.recipe_version_id
            assert action == {
                "title": titles[dish],
                "dish": DISH_NUMBERS[dish],
                "kind": event.event_type,
                "rating": event.rating_value,
                "positions": [order.index(dish) + 1 for order in orders],
            }
            previous = orders


def test_explanations_distinguish_evidence_from_each_fallback(
    data: comparison.ComparisonData,
) -> None:
    theo = next(profile for profile in data["profiles"] if profile["key"] == "theo")
    first = theo["steps"][1]["rankings"]
    assert first[0][0]["title"] == first[1][0]["title"] == "Pesto Gnocchi"
    assert "4 ingredients" in first[0][0]["reason"]
    assert "basil and garlic with Basil Pesto Toast" in first[1][0]["reason"]
    after_rating = theo["steps"][5]["rankings"][2][0]
    assert after_rating["title"] == "Ginger Fried Rice"
    assert after_rating["previous"] == 42
    assert "6 cooks" in after_rating["reason"]
    for profile in data["profiles"]:
        steps = profile["steps"]
        assert steps[0] == data["profiles"][0]["steps"][0]
        baseline, content, _, hybrid = steps[0]["rankings"]
        assert all(card["route"] == "catalog" for card in baseline)
        assert all(card["route"] == "prior" for card in content)
        assert all(card["route"] == "fallback" for card in hybrid)
        assert [c["dish"] for c in hybrid] == [c["dish"] for c in baseline]
        for i, step in enumerate(steps[:MIN_PROFILE_SIGNAL_ITEMS]):
            _, content, collaborative, hybrid = step["rankings"]
            assert [c["dish"] for c in collaborative] == [c["dish"] for c in content]
            assert all(c["route"] == "content_fallback" for c in collaborative)
            if i:
                assert all(c["route"] == "content_fallback" for c in hybrid)
        supported = steps[MIN_PROFILE_SIGNAL_ITEMS:]
        assert all(
            any(c["route"] == "neighbors" for c in step["rankings"][2]) for step in supported
        )
        assert any(
            {card["route"] for card in step["rankings"][3]} == {"hybrid", "content_fallback"}
            for step in supported
        )
        assert any(
            card["route"] == "hybrid" and min(card["positions"][:2]) > 4
            for step in supported
            for card in step["rankings"][3]
        )


def test_final_save_never_changes_the_rankings_or_other_timelines(
    data: comparison.ComparisonData, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = comparison_snapshot()
    serialized = json.dumps(data)
    assert all(
        str(e.user_id) not in serialized and str(e.id) not in serialized for e in snapshot.events
    )
    assert all(str(r.id) not in serialized for r in snapshot.recipes)
    original = data["profiles"][0]
    first = original["steps"][-1]["rankings"][0]
    new_save = next(
        card["dish"] for card in first if card["dish"] != original["later_save"]["dish"]
    )
    version = next(key for key, value in DISH_NUMBERS.items() if value == new_save)
    revised = validate_snapshot(
        replace(
            snapshot,
            events=tuple(
                replace(e, recipe_version_id=version)
                if e.user_id == EXAMPLES[0].user_id and e.occurred_at >= snapshot.cutoff
                else e
                for e in snapshot.events
            ),
        )
    )
    monkeypatch.setattr(comparison, "comparison_snapshot", lambda: revised)
    after = comparison.comparison_data()
    assert data["digest"] != after["digest"]
    assert after["profiles"][0]["later_save"]["dish"] == new_save
    assert original["steps"] == after["profiles"][0]["steps"]
    assert data["profiles"][1:] == after["profiles"][1:]


def test_comparison_refuses_to_bypass_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = comparison_snapshot()
    monkeypatch.setattr(comparison, "comparison_snapshot", lambda: replace(snapshot, events=()))
    with pytest.raises(ValueError, match="readiness"):
        comparison.comparison_data()
