import json
from pathlib import Path

import pytest
from app.services.content_scoring import ContentPolicy

import recipe_lab_evaluation.content_study as study
from recipe_lab_evaluation.cli import main
from recipe_lab_evaluation.content_fixtures import holdout_snapshot, validation_snapshots
from recipe_lab_evaluation.dataset import EvaluationSnapshot


def test_validation_and_policy_guard_leave_holdout_unopened(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected_read() -> EvaluationSnapshot:
        pytest.fail("opened the final cohort before freezing the selected policy")

    monkeypatch.setattr(study, "holdout_snapshot", unexpected_read)
    monkeypatch.setattr(study, "SERVING_POLICY", ContentPolicy())
    assert main(["content-study", "--validation-only"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "validation_only"
    assert "holdout" not in report
    validation = report["validation"]
    assert len(validation["folds"]) == 2
    assert len(validation["mean_ndcg_at_4"]) == 8
    assert validation["selected"] == "inverse_neutral_no_views"
    assert validation["mean_ndcg_at_4"][validation["selected"]] == "0.497910"
    assert main(["content-study"]) == 2
    assert "validation differs" in capsys.readouterr().err


def test_reused_validation_cohort_cannot_be_reported_as_holdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(study, "holdout_snapshot", lambda: validation_snapshots()[0])
    with pytest.raises(ValueError, match="later and use separate profiles"):
        study.content_study()


def test_study_repeats_and_exposes_tradeoffs_without_profile_data(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    args = ["content-study", "--output", str(path)]
    assert main(args) == 0
    first = path.read_bytes()
    assert main(args) == 0
    assert path.read_bytes() == first
    snapshot = holdout_snapshot()
    assert all(str(event.user_id).encode() not in first for event in snapshot.events)
    assert all(recipe.title.encode() not in first for recipe in snapshot.recipes)
    report = json.loads(first)
    assert report["status"] == "complete"
    assert report["activation"] == "requires_review"
    holdout = report["holdout"]
    assert holdout["sha256"] == snapshot.sha256
    assert holdout["paired_ndcg_at_4_vs_content_v1"] == {"wins": 4, "ties": 4, "losses": 5}
    segments = holdout["segments"]
    assert {k: v["content-v2"]["profiles"] for k, v in segments.items()} == {
        "all": 13,
        "cold": 2,
        "sparse": 5,
        "established": 6,
        "novel_family": 10,
        "related_family": 3,
        "revision": 1,
    }
    scores = segments["all"]
    assert scores["content-v2"]["positives"] == 15
    assert scores["content-v2"]["ndcg_at_4"] == "0.543896"
    assert scores["content-v2"]["mean_distinct_families_at_4"] == "3.615385"
    assert scores["without_family_cap"]["mean_distinct_families_at_4"] == "2.384615"
    assert scores["content-v2"]["unfilled_slots_at_4"] == 2
    assert scores["without_family_cap"]["unfilled_slots_at_4"] == 0
    assert scores["with_explanation_filter"]["unfilled_slots_at_4"] == 23
    assert scores["baseline_with_explanation_filter"]["unfilled_slots_at_4"] == 8
    assert segments["cold"]["with_explanation_filter"]["ndcg_at_4"] == "0.000000"
    assert segments["sparse"]["content-v1"]["ndcg_at_4"] == "0.726186"
