import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from recipe_lab_evaluation.cli import main
from recipe_lab_evaluation.dataset import (
    EvaluationSnapshot,
    canonical_json,
    snapshot_to_json,
)
from recipe_lab_evaluation.eligibility_fixtures import eligibility_fixture
from recipe_lab_evaluation.replay import replay_report
from recipe_lab_evaluation.reporting import serialize_report_document
from recipe_lab_evaluation.simulator import CohortSimulationConfig, simulate_preference_cohort
from recipe_lab_evaluation.split import split_snapshot


def test_replay_cli_freezes_provenance_and_only_returns_aggregates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = eligibility_fixture()
    source = tmp_path / "input.json"
    output = tmp_path / "nested" / "report.json"
    reordered = replace(
        snapshot,
        eligibility=snapshot.eligibility[::-1],
        events=snapshot.events[::-1],
        recipes=snapshot.recipes[::-1],
    )
    source.write_text(snapshot_to_json(reordered), encoding="utf-8")
    assert main(["replay", "--snapshot", str(source), "--output", str(output)]) == 0
    assert main(["replay", "--fixture", "catalog"]) == 0
    raw = capsys.readouterr().out
    assert output.read_bytes() == raw.encode()
    assert raw == serialize_report_document(replay_report(reordered))
    assert all(str(event.user_id) not in raw for event in snapshot.events)
    assert all(str(recipe.id) not in raw and recipe.title not in raw for recipe in snapshot.recipes)
    assert all(note not in raw for note in snapshot.limitations)
    report = json.loads(raw)
    assert report["status"] == "complete"
    provenance = report["provenance"]
    assert provenance["snapshot_sha256"] == snapshot.sha256
    assert provenance["parameters"]["ks"] == [1, 4]
    assert report["run_id"] == sha256(canonical_json(provenance).encode()).hexdigest()
    for target in ("exact_edition", "stable_recipe"):
        results = report[target]
        assert results["full"] == results["bounded"]
        assert results["shortlist_recall"] == "1.000000"
        assert [row["k"] for row in results["full"]] == [1, 4]


def test_stress_replay_does_not_drop_missed_positives_from_rank_metrics(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["replay", "--fixture", "stress"]) == 0
    report = json.loads(capsys.readouterr().out)
    exact, stable = report["exact_edition"], report["stable_recipe"]
    assert report["population"]["minimum_unseen"] > report["population"]["maximum_shortlist"]
    assert exact["shortlist_hits"] == 3
    assert exact["shortlist_recall"] == "0.600000"
    assert stable["shortlist_hits"] == 4
    assert stable["shortlist_recall"] == "0.666667"
    for results in (exact, stable):
        full, bounded = results["full"][1], results["bounded"][1]
        assert full["support"] == bounded["support"]
        assert full["recall"] == "1.000000"
        assert bounded["recall"] == "0.750000"


def test_only_a_later_revision_can_supply_a_stable_only_positive() -> None:
    snapshot = eligibility_fixture()
    later = next(
        recipe
        for recipe in snapshot.recipes
        if recipe.relation_kind == "revision" and recipe.created_at > snapshot.cutoff
    )
    event = next(event for event in snapshot.events if event.recipe_version_id == later.id)
    single = replace(snapshot, events=(event,))
    report = json.loads(serialize_report_document(replay_report(single)))
    assert report["exact_edition"]["shortlist_recall"] is None
    assert report["exact_edition"]["full"][0]["ndcg"] is None
    assert report["stable_recipe"]["counts"]["eligible_users"] == 1
    assert report["stable_recipe"]["shortlist_recall"] == "1.000000"
    empty = replay_report(replace(single, events=()))
    assert empty["status"] == "insufficient_data"


def test_simulation_preserves_v4_and_ignores_later_features() -> None:
    catalog = replace(eligibility_fixture(), events=())
    config = CohortSimulationConfig(profile_count=12, seed=298)
    simulated = simulate_preference_cohort(catalog, config)
    without_future = replace(
        catalog, recipes=tuple(row for row in catalog.recipes if row.created_at < catalog.cutoff)
    )
    assert simulated.events == simulate_preference_cohort(without_future, config).events
    assert simulated.eligibility == catalog.eligibility
    assert simulated.eligibility_policy_version == catalog.eligibility_policy_version
    assert simulated.schema_version == catalog.schema_version
    assert {event.recipe_version_id for event in simulated.events} <= {
        row.recipe_version_id for row in catalog.eligibility if row.recommendable
    }
    assert split_snapshot(simulated).counts.eligible_users == config.profile_count


def test_replay_rejects_legacy_or_overwrite_without_changing_input(
    tmp_path: Path, synthetic_snapshot: EvaluationSnapshot, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "legacy.json"
    original = snapshot_to_json(synthetic_snapshot).encode()
    source.write_bytes(original)
    assert main(["replay", "--snapshot", str(source)]) == 2
    assert "requires snapshot v4" in capsys.readouterr().err
    assert main(["replay", "--snapshot", str(source), "--output", str(source)]) == 2
    assert "overwrite" in capsys.readouterr().err
    assert source.read_bytes() == original
    with pytest.raises(ValueError, match="requires snapshot v4"):
        split_snapshot(synthetic_snapshot, relevance="stable_recipe")
