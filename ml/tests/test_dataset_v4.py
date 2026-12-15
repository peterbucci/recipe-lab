import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from recipe_lab_evaluation.dataset import (
    ELIGIBILITY_POLICY_VERSION,
    SNAPSHOT_SCHEMA_VERSION,
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    SnapshotEligibility,
    SnapshotEvent,
    SnapshotRecipe,
    SnapshotStructuralFingerprint,
    SnapshotValidationError,
    create_snapshot,
    parse_snapshot_json,
    snapshot_to_json,
    validate_snapshot,
)

_CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
_BEFORE = _CUTOFF - timedelta(days=1)


@pytest.fixture
def snapshot() -> EvaluationSnapshot:
    original = SnapshotRecipe(
        id=UUID(int=1),
        recipe_id=UUID(int=101),
        lineage_id=UUID(int=201),
        version_number=1,
        edition_number=1,
        relation_kind="original",
        title="Broth",
        created_at=_BEFORE,
        published_at=_BEFORE,
        ingredient_measures=(),
        category_ids=(UUID(int=31), UUID(int=32)),
        action_type_ids=(UUID(int=41), UUID(int=42)),
        structural_fingerprints=(SnapshotStructuralFingerprint("structure-v1", "a" * 64),),
    )
    correction = replace(
        original,
        id=UUID(int=2),
        version_number=2,
        edition_number=2,
        relation_kind="revision",
        base_recipe_version_id=original.id,
        declared_change_reason="correction",
    )
    adaptation = replace(
        original,
        id=UUID(int=3),
        recipe_id=UUID(int=102),
        version_number=3,
        relation_kind="adaptation",
        base_recipe_version_id=correction.id,
    )
    later = replace(
        correction,
        id=UUID(int=4),
        version_number=4,
        edition_number=3,
        base_recipe_version_id=correction.id,
        published_at=_CUTOFF,
    )
    return create_snapshot(
        schema_version=V4_SNAPSHOT_SCHEMA_VERSION,
        dataset_id="synthetic-cutoff",
        cutoff=_CUTOFF,
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
        limitations=("A withheld edition has no scoreable features.",),
        recipes=(original, correction, adaptation, later),
        eligibility=(
            SnapshotEligibility(correction.id, UUID(int=101), UUID(int=201), True),
            SnapshotEligibility(adaptation.id, UUID(int=102), UUID(int=201), True),
            SnapshotEligibility(UUID(int=5), UUID(int=103), UUID(int=202), False),
        ),
        events=(
            SnapshotEvent(UUID(int=7), UUID(int=8), later.id, "save", _CUTOFF, True, None, None),
        ),
    )


def test_v4_canonicalizes_sets_and_hashes_eligibility_and_features(
    snapshot: EvaluationSnapshot,
) -> None:
    encoded = snapshot_to_json(snapshot)
    document = json.loads(encoded)
    assert document["schema_version"] == "recipe-lab-evaluation-snapshot-v4"
    assert document["eligibility_policy_version"] == "current-at-cutoff-v1"
    assert set(document["eligibility"][-1]) == {
        "recipe_version_id",
        "recipe_id",
        "lineage_id",
        "recommendable",
    }
    assert snapshot.sha256 == hashlib.sha256(encoded.rstrip().encode()).hexdigest()
    document["recipes"].reverse()
    document["eligibility"].reverse()
    for recipe in document["recipes"]:
        recipe["category_ids"].reverse()
        recipe["action_type_ids"].reverse()
    assert parse_snapshot_json(json.dumps(document)) == snapshot
    assert snapshot_to_json(validate_snapshot(snapshot)) == encoded

    document["eligibility"][0]["recipe_version_id"] = str(UUID(int=6))
    assert parse_snapshot_json(json.dumps(document)).sha256 != snapshot.sha256
    document["eligibility"][0]["recipe_version_id"] = str(UUID(int=5))
    document["recipes"][0]["action_type_ids"] = []
    assert parse_snapshot_json(json.dumps(document)).sha256 != snapshot.sha256


@pytest.mark.parametrize(
    ("section", "index", "patch", "error"),
    [
        ("eligibility", 0, {"recipe_version_id": str(UUID(int=1))}, "older edition"),
        ("eligibility", 0, {"recipe_version_id": str(UUID(int=4))}, "before the cutoff"),
        ("eligibility", 0, {"lineage_id": str(UUID(int=299))}, "conflicting lineage"),
        ("eligibility", 0, {"recipe_id": str(UUID(int=102))}, "unique recipe"),
        ("eligibility", 0, {"recipe_version_id": str(UUID(int=3))}, "unique recipe"),
        ("eligibility", 0, {"recipe_id": str(UUID(int=999))}, "matching recipe"),
        ("eligibility", 0, {"recommendable": False}, "cannot include features"),
        ("eligibility", 2, {"recommendable": True}, "matching recipe"),
        ("eligibility", 2, {"recommendable": 0}, "must be a boolean"),
        ("eligibility", 2, {"title": "withheld"}, "unexpected"),
        ("eligibility", 2, {"structural_fingerprints": []}, "unexpected"),
        ("recipes", 0, {"category_ids": ["not an identity"]}, "UUID"),
        ("recipes", 0, {"action_type_ids": [str(UUID(int=1))] * 2}, "duplicates"),
        ("recipes", 0, {"instructions": "private"}, "unexpected"),
        ("recipes", 1, {"version_number": 1}, "lineage and version"),
        ("recipes", 1, {"base_recipe_version_id": str(UUID(int=6))}, "preceding edition"),
        (
            "recipes",
            2,
            {"base_recipe_version_id": None, "relation_kind": "original"},
            "two original recipes",
        ),
        ("recipes", 2, {"base_recipe_version_id": str(UUID(int=4))}, "base must precede"),
        ("recipes", 2, {"base_recipe_version_id": str(UUID(int=5))}, "withheld base"),
        ("events", 0, {"recipe_version_id": str(UUID(int=5))}, "unknown recipe"),
        ("events", 0, {"occurred_at": _BEFORE.isoformat()}, "before its source recipe"),
    ],
)
def test_v4_rejects_conflicting_identity_private_fields_and_leakage(
    snapshot: EvaluationSnapshot, section: str, index: int, patch: dict[str, Any], error: str
) -> None:
    document = json.loads(snapshot_to_json(snapshot))
    document[section][index].update(patch)
    with pytest.raises(SnapshotValidationError, match=error):
        parse_snapshot_json(json.dumps(document))


def test_redaction_cannot_create_a_fork_in_a_revision_chain(snapshot: EvaluationSnapshot) -> None:
    first = snapshot.recipes[1]
    missing = UUID(int=99)
    branched = (
        replace(first, base_recipe_version_id=missing),
        replace(snapshot.recipes[3], edition_number=4, base_recipe_version_id=missing),
        snapshot.recipes[2],
    )
    with pytest.raises(SnapshotValidationError, match="two revision successors"):
        validate_snapshot(replace(snapshot, recipes=branched))


def test_v4_never_infers_eligibility_or_silently_downgrades(snapshot: EvaluationSnapshot) -> None:
    with pytest.raises(SnapshotValidationError, match="missing eligibility"):
        validate_snapshot(replace(snapshot, eligibility=snapshot.eligibility[1:]))
    with pytest.raises(SnapshotValidationError, match="eligibility_policy_version"):
        validate_snapshot(replace(snapshot, eligibility_policy_version="unknown"))
    with pytest.raises(SnapshotValidationError, match="require snapshot v4"):
        snapshot_to_json(replace(snapshot, schema_version=SNAPSHOT_SCHEMA_VERSION))
    document = json.loads(snapshot_to_json(snapshot))
    del document["eligibility"]
    with pytest.raises(SnapshotValidationError, match="missing"):
        parse_snapshot_json(json.dumps(document))


def test_v4_hides_current_content_even_for_direct_dataclass_writes(
    snapshot: EvaluationSnapshot,
) -> None:
    hidden = replace(snapshot.eligibility[0], recommendable=False)
    withheld = replace(snapshot, eligibility=(hidden, *snapshot.eligibility[1:]))
    with pytest.raises(SnapshotValidationError, match="cannot include features"):
        snapshot_to_json(withheld)

    # The earlier feature can still describe history and the adaptation can
    # reference its redacted parent. Neither needs that parent's content.
    safe = replace(withheld, recipes=tuple(r for r in snapshot.recipes if r.id != UUID(int=2)))
    parsed = parse_snapshot_json(snapshot_to_json(safe))
    assert parsed.eligibility[0] == hidden
    assert {r.id for r in parsed.recipes} == {UUID(int=1), UUID(int=3), UUID(int=4)}


def test_v4_rejects_eligibility_before_a_known_first_publication(
    snapshot: EvaluationSnapshot,
) -> None:
    future = replace(
        snapshot.recipes[0],
        id=UUID(int=6),
        recipe_id=snapshot.eligibility[-1].recipe_id,
        lineage_id=snapshot.eligibility[-1].lineage_id,
        published_at=_CUTOFF,
    )
    with pytest.raises(SnapshotValidationError, match="first edition"):
        validate_snapshot(replace(snapshot, recipes=(*snapshot.recipes, future)))
