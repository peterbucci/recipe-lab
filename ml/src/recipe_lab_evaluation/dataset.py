from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

from .json_codec import (
    JsonCodecError,
    JsonDocumentLimits,
    decode_json_document,
    load_json_document,
)

V4_SNAPSHOT_SCHEMA_VERSION = "recipe-lab-evaluation-snapshot-v4"
ELIGIBILITY_POLICY_VERSION = "current-at-cutoff-v1"
SNAPSHOT_SCHEMA_VERSION = "recipe-lab-evaluation-snapshot-v3"
STRUCTURED_MEASURE_SNAPSHOT_SCHEMA_VERSION = "recipe-lab-evaluation-snapshot-v2"
LEGACY_SNAPSHOT_SCHEMA_VERSION = "recipe-lab-evaluation-snapshot-v1"
_GOVERNED_SCHEMAS = frozenset({SNAPSHOT_SCHEMA_VERSION, V4_SNAPSHOT_SCHEMA_VERSION})
_SNAPSHOT_JSON_LIMITS = JsonDocumentLimits(
    maximum_utf8_bytes=512 * 1024 * 1024,
    maximum_depth=32,
    maximum_nodes=16_000_000,
)

type EventType = Literal["view", "save", "rating", "fork"]
type MeasureKind = Literal["exact", "range", "qualitative"]
type QualitativeMeasure = Literal["to_taste", "as_needed", "unspecified"]
type RecipeRelationKind = Literal["original", "adaptation", "revision"]
type DeclaredChangeReason = Literal["correction", "update"]


class SnapshotValidationError(ValueError):
    """Raised when an evaluation snapshot violates the versioned contract."""


@dataclass(frozen=True, slots=True)
class SnapshotIngredientMeasure:
    ingredient_id: UUID
    kind: MeasureKind
    quantity_min: Decimal | None
    quantity_max: Decimal | None
    measurement_unit_id: UUID | None
    package_size_id: UUID | None
    qualitative_value: QualitativeMeasure | None


@dataclass(frozen=True, slots=True)
class SnapshotStructuralFingerprint:
    algorithm_version: str
    digest: str


@dataclass(frozen=True, slots=True)
class SnapshotRecipe:
    id: UUID
    created_at: datetime
    title: str
    version_number: int
    ingredient_measures: tuple[SnapshotIngredientMeasure, ...]
    legacy_ingredient_ids: tuple[UUID, ...] = ()
    recipe_id: UUID | None = None
    edition_number: int | None = None
    base_recipe_version_id: UUID | None = None
    relation_kind: RecipeRelationKind | None = None
    declared_change_reason: DeclaredChangeReason | None = None
    published_at: datetime | None = None
    structural_fingerprints: tuple[SnapshotStructuralFingerprint, ...] = ()
    lineage_id: UUID | None = None
    category_ids: tuple[UUID, ...] = ()
    action_type_ids: tuple[UUID, ...] = ()
    servings: Decimal | None = None

    @property
    def ingredient_ids(self) -> tuple[UUID, ...]:
        """Return the distinct canonical identities consumed by identity-only models."""

        ingredient_ids = {measure.ingredient_id for measure in self.ingredient_measures}
        ingredient_ids.update(self.legacy_ingredient_ids)
        return tuple(sorted(ingredient_ids, key=lambda ingredient_id: ingredient_id.int))


@dataclass(frozen=True, slots=True)
class SnapshotEligibility:
    """Current edition of one stable recipe, including a withheld current edition."""

    recipe_version_id: UUID
    recipe_id: UUID
    lineage_id: UUID
    recommendable: bool


@dataclass(frozen=True, slots=True)
class SnapshotEvent:
    id: UUID
    user_id: UUID
    recipe_version_id: UUID
    event_type: EventType
    occurred_at: datetime
    saved_value: bool | None
    rating_value: int | None
    related_recipe_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class EvaluationSnapshot:
    schema_version: str
    dataset_id: str
    cutoff: datetime
    limitations: tuple[str, ...]
    recipes: tuple[SnapshotRecipe, ...]
    events: tuple[SnapshotEvent, ...]
    sha256: str
    eligibility: tuple[SnapshotEligibility, ...] = ()
    eligibility_policy_version: str | None = None


def canonical_json(document: object) -> str:
    """Return the stable JSON representation used for snapshot and report hashes."""

    return json.dumps(
        document,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise SnapshotValidationError("snapshot timestamps must use an explicit UTC offset")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = format(value, "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized or "0"


def _measure_document(measure: SnapshotIngredientMeasure) -> dict[str, object]:
    return {
        "ingredient_id": str(measure.ingredient_id),
        "kind": measure.kind,
        "quantity_min": _decimal_text(measure.quantity_min),
        "quantity_max": _decimal_text(measure.quantity_max),
        "measurement_unit_id": (
            str(measure.measurement_unit_id) if measure.measurement_unit_id is not None else None
        ),
        "package_size_id": (
            str(measure.package_size_id) if measure.package_size_id is not None else None
        ),
        "qualitative_value": measure.qualitative_value,
    }


def _normalized_document(
    *,
    schema_version: str,
    dataset_id: str,
    cutoff: datetime,
    limitations: tuple[str, ...],
    recipes: tuple[SnapshotRecipe, ...],
    events: tuple[SnapshotEvent, ...],
    eligibility: tuple[SnapshotEligibility, ...],
    eligibility_policy_version: str | None,
) -> dict[str, object]:
    recipes_document: list[dict[str, object]]
    if schema_version == LEGACY_SNAPSHOT_SCHEMA_VERSION:
        recipes_document = [
            {
                "id": str(recipe.id),
                "created_at": _timestamp(recipe.created_at),
                "title": recipe.title,
                "version_number": recipe.version_number,
                "ingredient_ids": [
                    str(ingredient_id) for ingredient_id in recipe.legacy_ingredient_ids
                ],
            }
            for recipe in recipes
        ]
    elif schema_version == STRUCTURED_MEASURE_SNAPSHOT_SCHEMA_VERSION:
        recipes_document = [
            {
                "id": str(recipe.id),
                "created_at": _timestamp(recipe.created_at),
                "title": recipe.title,
                "version_number": recipe.version_number,
                "ingredient_measures": [
                    _measure_document(measure) for measure in recipe.ingredient_measures
                ],
            }
            for recipe in recipes
        ]
    else:
        recipes_document = [
            {
                "id": str(recipe.id),
                "recipe_id": str(recipe.recipe_id) if recipe.recipe_id is not None else None,
                "created_at": _timestamp(recipe.created_at),
                "published_at": (
                    _timestamp(recipe.published_at) if recipe.published_at is not None else None
                ),
                "title": recipe.title,
                "version_number": recipe.version_number,
                "edition_number": recipe.edition_number,
                "base_recipe_version_id": (
                    str(recipe.base_recipe_version_id)
                    if recipe.base_recipe_version_id is not None
                    else None
                ),
                "relation_kind": recipe.relation_kind,
                "declared_change_reason": recipe.declared_change_reason,
                "structural_fingerprints": [
                    {
                        "algorithm_version": fingerprint.algorithm_version,
                        "digest": fingerprint.digest,
                    }
                    for fingerprint in recipe.structural_fingerprints
                ],
                "ingredient_measures": [
                    _measure_document(measure) for measure in recipe.ingredient_measures
                ],
            }
            for recipe in recipes
        ]
    document: dict[str, object] = {
        "schema_version": schema_version,
        "dataset_id": dataset_id,
        "cutoff": _timestamp(cutoff),
        "limitations": list(limitations),
        "recipes": recipes_document,
        "events": [
            {
                "id": str(event.id),
                "user_id": str(event.user_id),
                "recipe_version_id": str(event.recipe_version_id),
                "event_type": event.event_type,
                "occurred_at": _timestamp(event.occurred_at),
                "saved_value": event.saved_value,
                "rating_value": event.rating_value,
                "related_recipe_version_id": (
                    str(event.related_recipe_version_id)
                    if event.related_recipe_version_id is not None
                    else None
                ),
            }
            for event in events
        ],
    }
    if schema_version == V4_SNAPSHOT_SCHEMA_VERSION:
        for feature, recipe in zip(recipes_document, recipes, strict=True):
            feature["lineage_id"] = str(recipe.lineage_id)
            feature["category_ids"] = [str(key) for key in sorted(recipe.category_ids)]
            feature["action_type_ids"] = [str(key) for key in sorted(recipe.action_type_ids)]
            # Preserve the canonical bytes of v4 catalogs captured without yields.
            if recipe.servings is not None:
                feature["servings"] = _decimal_text(recipe.servings)
        document["eligibility_policy_version"] = eligibility_policy_version
        document["eligibility"] = [
            {
                "recipe_version_id": str(row.recipe_version_id),
                "recipe_id": str(row.recipe_id),
                "lineage_id": str(row.lineage_id),
                "recommendable": row.recommendable,
            }
            for row in sorted(eligibility, key=lambda row: row.recipe_id)
        ]
    elif (
        eligibility_policy_version is not None
        or eligibility
        or any(
            recipe.lineage_id is not None
            or recipe.category_ids
            or recipe.action_type_ids
            or recipe.servings is not None
            for recipe in recipes
        )
    ):
        raise SnapshotValidationError("eligibility and lineage features require snapshot v4")
    return document


def _object(value: object, *, path: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise SnapshotValidationError(f"{path} must be an object")
    return cast(dict[str, object], value)


def _exact_keys(
    value: dict[str, object],
    *,
    expected: frozenset[str],
    path: str,
) -> None:
    actual = frozenset(value)
    if actual == expected:
        return
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    details: list[str] = []
    if missing:
        details.append(f"missing {missing}")
    if extra:
        details.append(f"unexpected {extra}")
    raise SnapshotValidationError(f"{path} has invalid keys: {', '.join(details)}")


def _string(value: object, *, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SnapshotValidationError(f"{path} must be a non-blank string")
    return value


def _uuid(value: object, *, path: str) -> UUID:
    raw = _string(value, path=path)
    try:
        return UUID(raw)
    except ValueError as error:
        raise SnapshotValidationError(f"{path} must be a UUID") from error


def _utc_datetime(value: object, *, path: str) -> datetime:
    raw = _string(value, path=path)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise SnapshotValidationError(f"{path} must be an ISO-8601 UTC timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise SnapshotValidationError(f"{path} must include an explicit UTC offset")
    return parsed.astimezone(UTC)


def _integer(value: object, *, path: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SnapshotValidationError(f"{path} must be an integer")
    if minimum is not None and value < minimum:
        raise SnapshotValidationError(f"{path} must be at least {minimum}")
    return value


def _array(value: object, *, path: str) -> list[object]:
    if not isinstance(value, list):
        raise SnapshotValidationError(f"{path} must be an array")
    return cast(list[object], value)


def _unique_ids(value: object, *, path: str) -> tuple[UUID, ...]:
    ids = tuple(
        _uuid(raw, path=f"{path}[{index}]") for index, raw in enumerate(_array(value, path=path))
    )
    if len(ids) != len(set(ids)):
        raise SnapshotValidationError(f"{path} must not contain duplicates")
    return tuple(sorted(ids))


def _optional_bool(value: object, *, path: str) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raise SnapshotValidationError(f"{path} must be a boolean or null")


def _optional_rating(value: object, *, path: str) -> int | None:
    if value is None:
        return None
    rating = _integer(value, path=path)
    if not 1 <= rating <= 5:
        raise SnapshotValidationError(f"{path} must be between 1 and 5")
    return rating


def _optional_uuid(value: object, *, path: str) -> UUID | None:
    return None if value is None else _uuid(value, path=path)


def _optional_decimal(value: object, *, path: str) -> Decimal | None:
    if value is None:
        return None
    raw = _string(value, path=path)
    try:
        parsed = Decimal(raw)
    except InvalidOperation as error:
        raise SnapshotValidationError(f"{path} must be a decimal string or null") from error
    if not parsed.is_finite():
        raise SnapshotValidationError(f"{path} must be finite")
    if parsed <= 0:
        raise SnapshotValidationError(f"{path} must be greater than zero")
    return parsed


_TOP_LEVEL_KEYS = frozenset(
    {"schema_version", "dataset_id", "cutoff", "limitations", "recipes", "events"}
)
_V4_KEYS = _TOP_LEVEL_KEYS | {"eligibility", "eligibility_policy_version"}
_ELIGIBILITY_KEYS = frozenset({"recipe_version_id", "recipe_id", "lineage_id", "recommendable"})
_RECIPE_V1_KEYS = frozenset({"id", "created_at", "title", "version_number", "ingredient_ids"})
_RECIPE_V2_KEYS = frozenset({"id", "created_at", "title", "version_number", "ingredient_measures"})
_RECIPE_V3_KEYS = frozenset(
    {
        "id",
        "recipe_id",
        "created_at",
        "published_at",
        "title",
        "version_number",
        "edition_number",
        "base_recipe_version_id",
        "relation_kind",
        "declared_change_reason",
        "structural_fingerprints",
        "ingredient_measures",
    }
)
_RECIPE_V4_KEYS = _RECIPE_V3_KEYS | {"lineage_id", "category_ids", "action_type_ids"}
_RECIPE_KEYS_BY_SCHEMA = {
    LEGACY_SNAPSHOT_SCHEMA_VERSION: _RECIPE_V1_KEYS,
    STRUCTURED_MEASURE_SNAPSHOT_SCHEMA_VERSION: _RECIPE_V2_KEYS,
    SNAPSHOT_SCHEMA_VERSION: _RECIPE_V3_KEYS,
    V4_SNAPSHOT_SCHEMA_VERSION: _RECIPE_V4_KEYS,
}
_INGREDIENT_MEASURE_KEYS = frozenset(
    {
        "ingredient_id",
        "kind",
        "quantity_min",
        "quantity_max",
        "measurement_unit_id",
        "package_size_id",
        "qualitative_value",
    }
)
_STRUCTURAL_FINGERPRINT_KEYS = frozenset({"algorithm_version", "digest"})
_EVENT_KEYS = frozenset(
    {
        "id",
        "user_id",
        "recipe_version_id",
        "event_type",
        "occurred_at",
        "saved_value",
        "rating_value",
        "related_recipe_version_id",
    }
)
_FINGERPRINT_ALGORITHM_PATTERN = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _parse_ingredient_measure(value: object, *, path: str) -> SnapshotIngredientMeasure:
    item = _object(value, path=path)
    _exact_keys(item, expected=_INGREDIENT_MEASURE_KEYS, path=path)
    kind_raw = _string(item["kind"], path=f"{path}.kind")
    if kind_raw not in {"exact", "range", "qualitative"}:
        raise SnapshotValidationError(f"{path}.kind is unsupported")
    kind = cast(MeasureKind, kind_raw)
    quantity_min = _optional_decimal(item["quantity_min"], path=f"{path}.quantity_min")
    quantity_max = _optional_decimal(item["quantity_max"], path=f"{path}.quantity_max")
    measurement_unit_id = _optional_uuid(
        item["measurement_unit_id"], path=f"{path}.measurement_unit_id"
    )
    package_size_id = _optional_uuid(item["package_size_id"], path=f"{path}.package_size_id")
    qualitative_raw = item["qualitative_value"]
    if qualitative_raw is None:
        qualitative_value = None
    else:
        qualitative_text = _string(qualitative_raw, path=f"{path}.qualitative_value")
        if qualitative_text not in {"to_taste", "as_needed", "unspecified"}:
            raise SnapshotValidationError(f"{path}.qualitative_value is unsupported")
        qualitative_value = cast(QualitativeMeasure, qualitative_text)

    valid_shape = (
        (
            kind == "exact"
            and quantity_min is not None
            and quantity_max is None
            and measurement_unit_id is not None
            and qualitative_value is None
        )
        or (
            kind == "range"
            and quantity_min is not None
            and quantity_max is not None
            and quantity_max > quantity_min
            and measurement_unit_id is not None
            and qualitative_value is None
        )
        or (
            kind == "qualitative"
            and quantity_min is None
            and quantity_max is None
            and measurement_unit_id is None
            and package_size_id is None
            and qualitative_value is not None
        )
    )
    if not valid_shape:
        raise SnapshotValidationError(f"{path} fields do not match its kind")
    return SnapshotIngredientMeasure(
        ingredient_id=_uuid(item["ingredient_id"], path=f"{path}.ingredient_id"),
        kind=kind,
        quantity_min=quantity_min,
        quantity_max=quantity_max,
        measurement_unit_id=measurement_unit_id,
        package_size_id=package_size_id,
        qualitative_value=qualitative_value,
    )


def _parse_structural_fingerprint(
    value: object,
    *,
    path: str,
) -> SnapshotStructuralFingerprint:
    item = _object(value, path=path)
    _exact_keys(item, expected=_STRUCTURAL_FINGERPRINT_KEYS, path=path)
    algorithm_version = _string(item["algorithm_version"], path=f"{path}.algorithm_version")
    if _FINGERPRINT_ALGORITHM_PATTERN.fullmatch(algorithm_version) is None:
        raise SnapshotValidationError(f"{path}.algorithm_version has an unsupported format")
    digest = _string(item["digest"], path=f"{path}.digest")
    if _SHA256_PATTERN.fullmatch(digest) is None:
        raise SnapshotValidationError(f"{path}.digest must be a lowercase SHA-256 digest")
    return SnapshotStructuralFingerprint(
        algorithm_version=algorithm_version,
        digest=digest,
    )


def _parse_recipe(value: object, index: int, *, schema_version: str) -> SnapshotRecipe:
    path = f"recipes[{index}]"
    item = _object(value, path=path)
    expected = _RECIPE_KEYS_BY_SCHEMA[schema_version]
    if schema_version == V4_SNAPSHOT_SCHEMA_VERSION and "servings" in item:
        expected = expected | {"servings"}
    _exact_keys(item, expected=expected, path=path)
    recipe_id: UUID | None = None
    edition_number: int | None = None
    base_recipe_version_id: UUID | None = None
    relation_kind: RecipeRelationKind | None = None
    declared_change_reason: DeclaredChangeReason | None = None
    published_at: datetime | None = None
    structural_fingerprints: tuple[SnapshotStructuralFingerprint, ...] = ()
    lineage_id: UUID | None = None
    category_ids: tuple[UUID, ...] = ()
    action_type_ids: tuple[UUID, ...] = ()
    servings: Decimal | None = None
    if schema_version == LEGACY_SNAPSHOT_SCHEMA_VERSION:
        ingredient_measures: tuple[SnapshotIngredientMeasure, ...] = ()
        legacy_ingredient_ids = _unique_ids(item["ingredient_ids"], path=f"{path}.ingredient_ids")
    else:
        if schema_version == V4_SNAPSHOT_SCHEMA_VERSION:
            lineage_id = _uuid(item["lineage_id"], path=f"{path}.lineage_id")
            category_ids = _unique_ids(item["category_ids"], path=f"{path}.category_ids")
            action_type_ids = _unique_ids(item["action_type_ids"], path=f"{path}.action_type_ids")
            servings = _optional_decimal(item.get("servings"), path=f"{path}.servings")
        ingredient_measures = tuple(
            _parse_ingredient_measure(raw, path=f"{path}.ingredient_measures[{measure_index}]")
            for measure_index, raw in enumerate(
                _array(item["ingredient_measures"], path=f"{path}.ingredient_measures")
            )
        )
        legacy_ingredient_ids = ()
        if schema_version in _GOVERNED_SCHEMAS:
            recipe_id = _uuid(item["recipe_id"], path=f"{path}.recipe_id")
            edition_number = _integer(
                item["edition_number"], path=f"{path}.edition_number", minimum=1
            )
            base_recipe_version_id = _optional_uuid(
                item["base_recipe_version_id"], path=f"{path}.base_recipe_version_id"
            )
            relation_kind_raw = _string(item["relation_kind"], path=f"{path}.relation_kind")
            if relation_kind_raw not in {"original", "adaptation", "revision"}:
                raise SnapshotValidationError(f"{path}.relation_kind is unsupported")
            relation_kind = cast(RecipeRelationKind, relation_kind_raw)
            declared_reason_raw = item["declared_change_reason"]
            if declared_reason_raw is not None:
                declared_reason_text = _string(
                    declared_reason_raw,
                    path=f"{path}.declared_change_reason",
                )
                if declared_reason_text not in {"correction", "update"}:
                    raise SnapshotValidationError(f"{path}.declared_change_reason is unsupported")
                declared_change_reason = cast(DeclaredChangeReason, declared_reason_text)
            published_at = _utc_datetime(item["published_at"], path=f"{path}.published_at")
            structural_fingerprints = tuple(
                _parse_structural_fingerprint(
                    raw,
                    path=f"{path}.structural_fingerprints[{fingerprint_index}]",
                )
                for fingerprint_index, raw in enumerate(
                    _array(
                        item["structural_fingerprints"],
                        path=f"{path}.structural_fingerprints",
                    )
                )
            )
            if not structural_fingerprints:
                raise SnapshotValidationError(
                    f"{path}.structural_fingerprints must contain governed fingerprint metadata"
                )
            algorithms = [fingerprint.algorithm_version for fingerprint in structural_fingerprints]
            if len(algorithms) != len(set(algorithms)):
                raise SnapshotValidationError(
                    f"{path}.structural_fingerprints must use unique algorithm versions"
                )

    exact_version_id = _uuid(item["id"], path=f"{path}.id")
    created_at = _utc_datetime(item["created_at"], path=f"{path}.created_at")
    if published_at is not None and published_at < created_at:
        raise SnapshotValidationError(f"{path}.published_at precedes recipe creation")
    if base_recipe_version_id == exact_version_id:
        raise SnapshotValidationError(f"{path}.base_recipe_version_id must differ from id")
    if relation_kind == "original" and not (
        edition_number == 1 and base_recipe_version_id is None and declared_change_reason is None
    ):
        raise SnapshotValidationError(f"{path} fields do not match an original edition")
    if relation_kind == "adaptation" and not (
        edition_number == 1
        and base_recipe_version_id is not None
        and declared_change_reason is None
    ):
        raise SnapshotValidationError(f"{path} fields do not match an adaptation")
    if relation_kind == "revision" and not (
        edition_number is not None and edition_number > 1 and base_recipe_version_id is not None
    ):
        raise SnapshotValidationError(f"{path} fields do not match a revision")

    return SnapshotRecipe(
        id=exact_version_id,
        created_at=created_at,
        title=_string(item["title"], path=f"{path}.title"),
        version_number=_integer(item["version_number"], path=f"{path}.version_number", minimum=1),
        ingredient_measures=ingredient_measures,
        legacy_ingredient_ids=legacy_ingredient_ids,
        recipe_id=recipe_id,
        edition_number=edition_number,
        base_recipe_version_id=base_recipe_version_id,
        relation_kind=relation_kind,
        declared_change_reason=declared_change_reason,
        published_at=published_at,
        lineage_id=lineage_id,
        category_ids=category_ids,
        action_type_ids=action_type_ids,
        servings=servings,
        structural_fingerprints=tuple(
            sorted(
                structural_fingerprints,
                key=lambda fingerprint: fingerprint.algorithm_version,
            )
        ),
    )


def _parse_event(value: object, index: int, *, allow_rating_clear: bool) -> SnapshotEvent:
    path = f"events[{index}]"
    item = _object(value, path=path)
    _exact_keys(item, expected=_EVENT_KEYS, path=path)
    event_type_raw = _string(item["event_type"], path=f"{path}.event_type")
    if event_type_raw not in {"view", "save", "rating", "fork"}:
        raise SnapshotValidationError(f"{path}.event_type is unsupported")
    event_type = cast(EventType, event_type_raw)
    saved_value = _optional_bool(item["saved_value"], path=f"{path}.saved_value")
    rating_value = _optional_rating(item["rating_value"], path=f"{path}.rating_value")
    related_raw = item["related_recipe_version_id"]
    related_recipe_version_id = (
        None
        if related_raw is None
        else _uuid(related_raw, path=f"{path}.related_recipe_version_id")
    )

    valid_shape = (
        (
            event_type == "view"
            and saved_value is None
            and rating_value is None
            and related_recipe_version_id is None
        )
        or (
            event_type == "save"
            and saved_value is not None
            and rating_value is None
            and related_recipe_version_id is None
        )
        or (
            event_type == "rating"
            and saved_value is None
            and (rating_value is not None or allow_rating_clear)
            and related_recipe_version_id is None
        )
        or (
            event_type == "fork"
            and saved_value is None
            and rating_value is None
            and related_recipe_version_id is not None
        )
    )
    if not valid_shape:
        raise SnapshotValidationError(f"{path} context does not match its event_type")

    recipe_version_id = _uuid(item["recipe_version_id"], path=f"{path}.recipe_version_id")
    if related_recipe_version_id == recipe_version_id:
        raise SnapshotValidationError(f"{path} fork source and child must differ")
    return SnapshotEvent(
        id=_uuid(item["id"], path=f"{path}.id"),
        user_id=_uuid(item["user_id"], path=f"{path}.user_id"),
        recipe_version_id=recipe_version_id,
        event_type=event_type,
        occurred_at=_utc_datetime(item["occurred_at"], path=f"{path}.occurred_at"),
        saved_value=saved_value,
        rating_value=rating_value,
        related_recipe_version_id=related_recipe_version_id,
    )


def _parse_eligibility(value: object, index: int) -> SnapshotEligibility:
    path = f"eligibility[{index}]"
    item = _object(value, path=path)
    _exact_keys(item, expected=_ELIGIBILITY_KEYS, path=path)
    recommendable = item["recommendable"]
    if not isinstance(recommendable, bool):
        raise SnapshotValidationError(f"{path}.recommendable must be a boolean")
    return SnapshotEligibility(
        recipe_version_id=_uuid(item["recipe_version_id"], path=f"{path}.recipe_version_id"),
        recipe_id=_uuid(item["recipe_id"], path=f"{path}.recipe_id"),
        lineage_id=_uuid(item["lineage_id"], path=f"{path}.lineage_id"),
        recommendable=recommendable,
    )


def _validate_eligibility(
    rows: tuple[SnapshotEligibility, ...],
    features: dict[UUID, SnapshotRecipe],
    cutoff: datetime,
) -> None:
    """Check the declared current editions without guessing from visible features."""

    by_recipe = {row.recipe_id: row for row in rows}
    by_version = {row.recipe_version_id: row for row in rows}
    if len(rows) != len(by_recipe) or len(rows) != len(by_version):
        raise SnapshotValidationError("eligibility must have unique recipe and version IDs")
    for row in rows:
        current = features.get(row.recipe_version_id)
        if not row.recommendable:
            if current is not None:
                raise SnapshotValidationError("withheld current edition cannot include features")
            continue
        if current is None or current.recipe_id != row.recipe_id:
            raise SnapshotValidationError("recommendable edition needs matching recipe features")
        if current.published_at is None or current.published_at >= cutoff:
            raise SnapshotValidationError("current edition must be published before the cutoff")

    lineage_by_recipe = {row.recipe_id: row.lineage_id for row in rows}
    versions: set[tuple[UUID, int]] = set()
    visible_origins: set[UUID] = set()
    revised_versions: set[UUID] = set()
    editions = {(r.recipe_id, r.edition_number): r.id for r in features.values()}
    for recipe in features.values():
        if (
            recipe.recipe_id is None
            or recipe.lineage_id is None
            or recipe.edition_number is None
            or recipe.published_at is None
        ):
            raise SnapshotValidationError("v4 features require edition and lineage metadata")
        if lineage_by_recipe.setdefault(recipe.recipe_id, recipe.lineage_id) != recipe.lineage_id:
            raise SnapshotValidationError("stable recipe has conflicting lineage IDs")
        key = (recipe.lineage_id, recipe.version_number)
        if key in versions:
            raise SnapshotValidationError("lineage and version number must be unique")
        versions.add(key)
        if recipe.relation_kind == "original":
            if recipe.lineage_id in visible_origins:
                raise SnapshotValidationError("lineage cannot have two original recipes")
            visible_origins.add(recipe.lineage_id)
        declared = by_recipe.get(recipe.recipe_id)
        if recipe.published_at < cutoff:
            if declared is None:
                raise SnapshotValidationError("pre-cutoff recipe is missing eligibility")
            current = features.get(declared.recipe_version_id)
            if (
                current is not None
                and current.edition_number is not None
                and recipe.edition_number > current.edition_number
            ):
                raise SnapshotValidationError("eligibility promotes an older edition")
        elif recipe.edition_number == 1 and declared is not None:
            raise SnapshotValidationError("first edition was not published before the cutoff")

        parent_id = recipe.base_recipe_version_id
        if parent_id is None:
            continue
        if recipe.relation_kind == "revision":
            if parent_id in revised_versions:
                raise SnapshotValidationError("an edition cannot have two revision successors")
            revised_versions.add(parent_id)
            previous = editions.get((recipe.recipe_id, recipe.edition_number - 1))
            if previous is not None and previous != parent_id:
                raise SnapshotValidationError("revision must reference the preceding edition")
        parent = features.get(parent_id)
        if parent is not None:
            if parent.lineage_id != recipe.lineage_id:
                raise SnapshotValidationError("base and child must share a lineage")
            if parent.version_number >= recipe.version_number or (
                parent.published_at is not None and parent.published_at > recipe.published_at
            ):
                raise SnapshotValidationError("base must precede the child in its lineage")
        elif parent_id in by_version:
            # A redacted current parent still has identity, but no feature payload.
            hidden = by_version[parent_id]
            if hidden.lineage_id != recipe.lineage_id or (
                (hidden.recipe_id == recipe.recipe_id) != (recipe.relation_kind == "revision")
            ):
                raise SnapshotValidationError("withheld base identity conflicts with child")
            if recipe.relation_kind == "revision" and recipe.published_at < cutoff:
                raise SnapshotValidationError("withheld current edition has a pre-cutoff successor")


def _parse_snapshot_document(raw: object) -> EvaluationSnapshot:
    document = _object(raw, path="snapshot")
    is_v4 = document.get("schema_version") == V4_SNAPSHOT_SCHEMA_VERSION
    _exact_keys(document, expected=_V4_KEYS if is_v4 else _TOP_LEVEL_KEYS, path="snapshot")

    schema_version = _string(document["schema_version"], path="schema_version")
    if schema_version not in _RECIPE_KEYS_BY_SCHEMA:
        raise SnapshotValidationError(
            f"unsupported schema_version {schema_version!r}; expected "
            f"one of {sorted(_RECIPE_KEYS_BY_SCHEMA)!r}"
        )
    dataset_id = _string(document["dataset_id"], path="dataset_id")
    cutoff = _utc_datetime(document["cutoff"], path="cutoff")

    limitation_values = _array(document["limitations"], path="limitations")
    limitations = tuple(
        sorted(
            _string(value, path=f"limitations[{index}]")
            for index, value in enumerate(limitation_values)
        )
    )
    if not limitations:
        raise SnapshotValidationError("limitations must contain at least one entry")
    if len(limitations) != len(set(limitations)):
        raise SnapshotValidationError("limitations must not contain duplicates")

    recipes = tuple(
        _parse_recipe(value, index, schema_version=schema_version)
        for index, value in enumerate(_array(document["recipes"], path="recipes"))
    )
    recipes_by_id = {recipe.id: recipe for recipe in recipes}
    recipe_ids = frozenset(recipes_by_id)
    if len(recipe_ids) != len(recipes):
        raise SnapshotValidationError("recipe IDs must be unique")
    if schema_version in _GOVERNED_SCHEMAS:
        edition_keys = {(recipe.recipe_id, recipe.edition_number) for recipe in recipes}
        if len(edition_keys) != len(recipes):
            raise SnapshotValidationError("stable recipe IDs and edition numbers must be unique")
        for index, recipe in enumerate(recipes):
            base = (
                recipes_by_id.get(recipe.base_recipe_version_id)
                if recipe.base_recipe_version_id is not None
                else None
            )
            if recipe.relation_kind == "revision" and base is not None:
                if base.recipe_id != recipe.recipe_id:
                    raise SnapshotValidationError(
                        f"recipes[{index}] revision base belongs to another stable recipe"
                    )
                if (
                    recipe.edition_number is None
                    or base.edition_number is None
                    or base.edition_number != recipe.edition_number - 1
                ):
                    raise SnapshotValidationError(
                        f"recipes[{index}] revision base is not the preceding edition"
                    )
            if (
                recipe.relation_kind == "adaptation"
                and base is not None
                and base.recipe_id == recipe.recipe_id
            ):
                raise SnapshotValidationError(
                    f"recipes[{index}] adaptation base belongs to the same stable recipe"
                )

    eligibility: tuple[SnapshotEligibility, ...] = ()
    policy = None
    if is_v4:
        if document["eligibility_policy_version"] != ELIGIBILITY_POLICY_VERSION:
            raise SnapshotValidationError("unsupported eligibility_policy_version")
        policy = ELIGIBILITY_POLICY_VERSION
        eligibility = tuple(
            _parse_eligibility(value, index)
            for index, value in enumerate(_array(document["eligibility"], path="eligibility"))
        )
        _validate_eligibility(eligibility, recipes_by_id, cutoff)
        eligibility = tuple(sorted(eligibility, key=lambda row: row.recipe_id))

    events = tuple(
        _parse_event(value, index, allow_rating_clear=is_v4)
        for index, value in enumerate(_array(document["events"], path="events"))
    )
    event_ids = {event.id for event in events}
    if len(event_ids) != len(events):
        raise SnapshotValidationError("event IDs must be unique")
    for index, event in enumerate(events):
        if event.recipe_version_id not in recipe_ids:
            raise SnapshotValidationError(f"events[{index}] references an unknown recipe")
        source = recipes_by_id[event.recipe_version_id]
        if source.created_at > event.occurred_at:
            raise SnapshotValidationError(
                f"events[{index}] occurs before its source recipe was created"
            )
        if (
            schema_version in _GOVERNED_SCHEMAS
            and source.published_at is not None
            and source.published_at > event.occurred_at
        ):
            raise SnapshotValidationError(
                f"events[{index}] occurs before its source recipe was published"
            )
        if (
            event.related_recipe_version_id is not None
            and event.related_recipe_version_id not in recipe_ids
        ):
            raise SnapshotValidationError(f"events[{index}] references an unknown fork child")
        if (
            event.related_recipe_version_id is not None
            and recipes_by_id[event.related_recipe_version_id].created_at > event.occurred_at
        ):
            raise SnapshotValidationError(
                f"events[{index}] occurs before its fork child was created"
            )
        if schema_version in _GOVERNED_SCHEMAS and event.related_recipe_version_id is not None:
            child = recipes_by_id[event.related_recipe_version_id]
            if child.published_at is not None and child.published_at > event.occurred_at:
                raise SnapshotValidationError(
                    f"events[{index}] occurs before its fork child was published"
                )
        if schema_version in _GOVERNED_SCHEMAS and event.event_type == "fork":
            child = recipes_by_id[cast(UUID, event.related_recipe_version_id)]
            if (
                child.relation_kind != "adaptation"
                or child.base_recipe_version_id != event.recipe_version_id
            ):
                raise SnapshotValidationError(
                    f"events[{index}] fork child is not an adaptation of its source"
                )

    normalized_recipes = tuple(sorted(recipes, key=lambda recipe: recipe.id.int))
    normalized_events = tuple(sorted(events, key=lambda event: (event.occurred_at, event.id.int)))
    normalized_document = _normalized_document(
        schema_version=schema_version,
        dataset_id=dataset_id,
        cutoff=cutoff,
        limitations=limitations,
        recipes=normalized_recipes,
        events=normalized_events,
        eligibility=eligibility,
        eligibility_policy_version=policy,
    )
    return EvaluationSnapshot(
        schema_version=schema_version,
        dataset_id=dataset_id,
        cutoff=cutoff,
        limitations=limitations,
        recipes=normalized_recipes,
        events=normalized_events,
        eligibility=eligibility,
        eligibility_policy_version=policy,
        sha256=hashlib.sha256(canonical_json(normalized_document).encode("utf-8")).hexdigest(),
    )


def parse_snapshot_json(text: str) -> EvaluationSnapshot:
    """Parse and fully validate the strict, versioned evaluation snapshot format."""

    try:
        raw = decode_json_document(
            text,
            limits=_SNAPSHOT_JSON_LIMITS,
            document_name="snapshot",
        )
    except JsonCodecError as error:
        raise SnapshotValidationError(str(error)) from error
    return _parse_snapshot_document(raw)


def load_snapshot(path: str | Path) -> EvaluationSnapshot:
    try:
        raw = load_json_document(
            path,
            limits=_SNAPSHOT_JSON_LIMITS,
            document_name="snapshot",
        )
    except JsonCodecError as error:
        raise SnapshotValidationError(str(error)) from error
    return _parse_snapshot_document(raw)


def _snapshot_document(snapshot: EvaluationSnapshot) -> dict[str, object]:
    return _normalized_document(
        schema_version=snapshot.schema_version,
        dataset_id=snapshot.dataset_id,
        cutoff=snapshot.cutoff,
        limitations=tuple(sorted(snapshot.limitations)),
        recipes=tuple(sorted(snapshot.recipes, key=lambda recipe: recipe.id.int)),
        events=tuple(sorted(snapshot.events, key=lambda event: (event.occurred_at, event.id.int))),
        eligibility=snapshot.eligibility,
        eligibility_policy_version=snapshot.eligibility_policy_version,
    )


def validate_snapshot(snapshot: EvaluationSnapshot) -> EvaluationSnapshot:
    """Validate and normalize an in-memory snapshot without a JSON encode/decode cycle."""

    return _parse_snapshot_document(_snapshot_document(snapshot))


def create_snapshot(
    *,
    dataset_id: str,
    cutoff: datetime,
    limitations: tuple[str, ...],
    recipes: tuple[SnapshotRecipe, ...],
    events: tuple[SnapshotEvent, ...],
    schema_version: str | None = None,
    eligibility: tuple[SnapshotEligibility, ...] = (),
    eligibility_policy_version: str | None = None,
) -> EvaluationSnapshot:
    """Create a validated snapshot from trusted extraction records.

    Existing in-memory evaluators continue to produce v2 and v3 documents.
    Pass v4 and its policy explicitly. Eligibility cannot be inferred from features.
    """

    if any(recipe.legacy_ingredient_ids for recipe in recipes):
        raise SnapshotValidationError(
            "cannot create a snapshot from legacy ID-only recipes; recapture the "
            "source so structured ingredient measures are available"
        )
    selected_schema_version = schema_version
    if selected_schema_version is None:
        has_v3_metadata = bool(recipes) and all(
            recipe.recipe_id is not None
            and recipe.edition_number is not None
            and recipe.relation_kind is not None
            and recipe.published_at is not None
            for recipe in recipes
        )
        selected_schema_version = (
            SNAPSHOT_SCHEMA_VERSION
            if has_v3_metadata
            else STRUCTURED_MEASURE_SNAPSHOT_SCHEMA_VERSION
        )
    if selected_schema_version not in {
        *_GOVERNED_SCHEMAS,
        STRUCTURED_MEASURE_SNAPSHOT_SCHEMA_VERSION,
    }:
        raise SnapshotValidationError("new snapshots must use the v4, v3 or v2 schema")
    document = _normalized_document(
        schema_version=selected_schema_version,
        dataset_id=dataset_id,
        cutoff=cutoff,
        limitations=tuple(sorted(limitations)),
        recipes=tuple(sorted(recipes, key=lambda recipe: recipe.id.int)),
        events=tuple(sorted(events, key=lambda event: (event.occurred_at, event.id.int))),
        eligibility=eligibility,
        eligibility_policy_version=eligibility_policy_version,
    )
    return _parse_snapshot_document(document)


def snapshot_to_json(snapshot: EvaluationSnapshot) -> str:
    # A caller can construct or replace a dataclass directly. Never emit features
    # for an ineligible current edition, even if the caller bypassed create_snapshot.
    if snapshot.schema_version == V4_SNAPSHOT_SCHEMA_VERSION:
        snapshot = validate_snapshot(snapshot)
    return canonical_json(_snapshot_document(snapshot)) + "\n"
