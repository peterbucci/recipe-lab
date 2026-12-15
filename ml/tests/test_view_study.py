"""Guard the separation of validation, final evidence and a production decision."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

import recipe_lab_evaluation.view_study as study
from recipe_lab_evaluation.cli import main
from recipe_lab_evaluation.dataset import EvaluationSnapshot
from recipe_lab_evaluation.view_fixtures import holdout_snapshot, validation_snapshots


def test_validation_and_mismatched_lock_never_open_holdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected_read() -> EvaluationSnapshot:
        pytest.fail("the holdout must stay sealed")

    monkeypatch.setattr(study, "holdout_snapshot", unexpected_read)
    assert main(["view-study", "--validation-only"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "validation_only"
    assert "holdout" not in report
    assert report["validation_sha256"] == study._FROZEN_VALIDATION
    assert report["validation"]["selected"] == "view_only_fallback"
    assert report["validation"]["eligible"] == ["ignore_views", "view_only_fallback"]
    monkeypatch.setattr(study, "_FROZEN_VALIDATION", "changed")
    assert main(["view-study"]) == 2
    assert "validation differs" in capsys.readouterr().err


def test_windows_reject_reused_cooks_and_reversed_dates() -> None:
    first, second = validation_snapshots()
    with pytest.raises(ValueError, match="separate fictional cooks"):
        study._validate_windows((first, second, first))
    with pytest.raises(ValueError, match="preceding window"):
        study._validate_windows((second, first))


def test_ties_prefer_less_use_of_views_and_one_conflict_loss_disqualifies() -> None:
    folds = [study._window(snapshot, paired=False) for snapshot in validation_snapshots()]
    for fold in folds:
        for policy in study._POLICIES:
            fold["segments"]["all"][policy]["ndcg_at_4"] = "0.5"
            group = fold["segments"]["conflicting"]
            group[policy] = group["ignore_views"].copy()
    assert study._selection(folds)[0] == "ignore_views"
    folds[0]["segments"]["all"]["weak_views"]["ndcg_at_4"] = "0.8"
    assert study._selection(folds)[0] == "weak_views"
    conflicts = folds[1]["segments"]["conflicting"]
    conflicts["weak_views"]["recall_at_4"] = "0"
    assert study._selection(folds)[0] == "ignore_views"


def test_paired_interval_resamples_whole_cook_differences() -> None:
    assert study._paired([Decimal("-0.5"), Decimal("0"), Decimal("0.25")]) == {
        "delta": "-0.083333",
        "bootstrap_95": ["-0.500000", "0.250000"],
        "wins": 1,
        "ties": 1,
        "losses": 1,
    }


def test_aggregate_report_repeats_and_counts_all_slots(tmp_path: Path) -> None:
    path = tmp_path / "study.json"
    args = ["view-study", "--output", str(path)]
    assert main(args) == 0
    first = path.read_bytes()
    assert main(args) == 0
    assert path.read_bytes() == first
    final = holdout_snapshot()
    assert all(str(event.user_id).encode() not in first for event in final.events)
    assert all(recipe.title.encode() not in first for recipe in final.recipes)
    report = json.loads(first)
    assert report["activation"] == "keep_baseline_v1"
    assert not report["relevance_passed"]
    assert {key for key, ok in report["relevance_checks"].items() if not ok} == {
        "ndcg_at_4_lift",
        "no_recall_at_4_loss",
        "conflicting_vs_baseline",
    }
    holdout = report["holdout"]
    assert holdout["sha256"] == final.sha256
    assert final.sha256 == "9d0e4738eca0b11ea354039689a49c0a0964f70b63f6e7eb0f2a794d64c85f43"
    groups = holdout["segments"]
    assert groups["views_only"]["view_only_fallback"]["unfilled_slots"] == 3
    assert groups["views_only"]["ignore_views"]["missing_by_reason"]["abstained"] == 80
    assert groups["conflicting"]["view_only_fallback"] == groups["conflicting"]["ignore_views"]
    for name, policies in groups.items():
        size = holdout["profiles"][name]
        for policy, result in policies.items():
            missing = sum(result["missing_by_reason"].values())
            assert missing == result["unfilled_slots"]
            assert Decimal(result["explained_slot_rate"]) * 4 * size == 4 * size - missing
            if policy != "baseline-v1":
                paired = result["paired_vs_baseline"]
                for metric in ("ndcg_at_4", "recall_at_4"):
                    row = paired[metric]
                    assert row["wins"] + row["ties"] + row["losses"] == size
                    delta = Decimal(result[metric]) - Decimal(policies["baseline-v1"][metric])
                    assert abs(Decimal(row["delta"]) - delta) <= Decimal("0.000002")
