import json
from dataclasses import replace
from unittest.mock import patch
from uuid import UUID

import pytest

from recipe_lab_evaluation import comparison, runner
from recipe_lab_evaluation.comparison_fixture import (
    DISH_NUMBERS,
    EXAMPLES,
    SEED,
    comparison_snapshot,
)
from recipe_lab_evaluation.dataset import validate_snapshot
from recipe_lab_evaluation.metrics import calculate_metrics
from recipe_lab_evaluation.models.collaborative_v1 import CollaborativeV1Model
from recipe_lab_evaluation.models.content_based_v1 import ContentBasedV1Model
from recipe_lab_evaluation.models.hybrid_v1 import HybridV1Model
from recipe_lab_evaluation.split import split_snapshot


def test_all_published_ranks_and_hits_match_the_evaluator() -> None:
    snapshot = comparison_snapshot()
    # The runner publishes only aggregate metrics. Observe the full orders it
    # passes to those metrics without substituting any scorer or changing fit.
    with patch.object(runner, "calculate_metrics", wraps=calculate_metrics) as metrics:
        report = runner.evaluate(
            snapshot,
            (ContentBasedV1Model(), CollaborativeV1Model(), HybridV1Model()),
            runner.EvaluationConfig(seed=SEED, ks=(len(snapshot.recipes),)),
        )
    assert report.status == "complete"
    orders: dict[str, dict[UUID, tuple[UUID, ...]]] = {
        model.model_id: call.kwargs["rankings"]
        for model, call in zip(report.models, metrics.call_args_list, strict=True)
    }
    data = comparison.comparison_data()
    assert data["digest"] == report.snapshot_sha256
    assert data["seed"] == report.seed
    assert data["cutoff"] == report.cutoff.isoformat().replace("+00:00", "Z")
    titles = {r.id: r.title for r in snapshot.recipes}
    models = [model["id"] for model in data["models"]]
    assert models == ["baseline-v1", "content-v1", "collaborative-v1", "hybrid-v1"]
    assert {m["id"]: m["version"] for m in data["models"]} == {
        model.model_id: model.version for model in report.models
    }
    cases = {c.user_id: c for c in split_snapshot(snapshot).cases}
    for cook, profile in zip(EXAMPLES, data["profiles"], strict=True):
        case = cases[cook.user_id]
        assert (profile["key"], profile["name"]) == (cook.key, cook.name)
        assert profile["candidate_count"] == len(case.candidate_ids)
        (label,) = case.relevant_ids
        assert profile["later_save"] == titles[label]
        expected = [orders[model][cook.user_id] for model in models]
        for ranking, cards in zip(expected, profile["rankings"], strict=True):
            for dish, card in zip(ranking[:4], cards, strict=True):
                assert card["title"] == titles[dish]
                assert card["dish"] == DISH_NUMBERS[dish]
                assert card["positions"] == [order.index(dish) + 1 for order in expected]
                assert card["hit"] == (dish == label)
                assert card["reason"]


def test_explanations_distinguish_evidence_from_each_fallback() -> None:
    data = comparison.comparison_data()
    new, one, established = data["profiles"]
    assert not new["history"]
    assert one["history"] == ["Saved Basil Pesto Toast"]
    assert len(established["history"]) == 5
    assert all(p["route"] == "catalog" for p in new["rankings"][0])
    assert all(p["route"] == "prior" for p in new["rankings"][1])
    assert all(p["route"] == "fallback" for p in new["rankings"][3])
    for profile in (new, one):
        assert all(p["route"] == "content_fallback" for p in profile["rankings"][2])
    assert all(p["route"] == "content_fallback" for p in one["rankings"][3])
    assert "3 ingredients" in one["rankings"][0][0]["reason"]
    assert "basil and garlic" in one["rankings"][1][0]["reason"]
    assert all(p["route"] == "neighbors" for p in established["rankings"][2])
    assert "16 cooks" in established["rankings"][2][0]["reason"]
    fallback, *supported = established["rankings"][3]
    assert fallback["route"] == "content_fallback"
    assert all(p["route"] == "hybrid" for p in supported)
    assert any(p["positions"][0] > 4 and p["positions"][1] > 4 for p in supported)


def test_synthetic_data_is_bounded_and_later_saves_never_influence_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = comparison.comparison_data()
    snapshot = comparison_snapshot()
    serialized = json.dumps(before)
    assert all(
        str(e.user_id) not in serialized and str(e.id) not in serialized for e in snapshot.events
    )
    assert all(str(r.id) not in serialized for r in snapshot.recipes)
    new = EXAMPLES[0]
    first = before["profiles"][0]["rankings"][0][0]["dish"]
    version = next(key for key, value in DISH_NUMBERS.items() if value == first)
    revised = validate_snapshot(
        replace(
            snapshot,
            events=tuple(
                replace(e, recipe_version_id=version) if e.user_id == new.user_id else e
                for e in snapshot.events
            ),
        )
    )
    monkeypatch.setattr(comparison, "comparison_snapshot", lambda: revised)
    after = comparison.comparison_data()
    assert after["digest"] != before["digest"]
    assert after["profiles"][0]["rankings"][0][0]["hit"]
    for profile in (before["profiles"][0], after["profiles"][0]):
        profile["later_save"] = ""
        for cards in profile["rankings"]:
            for card in cards:
                card["hit"] = False
    assert before["profiles"] == after["profiles"]


def test_comparison_refuses_to_bypass_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = comparison_snapshot()
    monkeypatch.setattr(comparison, "comparison_snapshot", lambda: replace(snapshot, events=()))
    with pytest.raises(ValueError, match="readiness"):
        comparison.comparison_data()
