"""Synthetic, fixed-cutoff comparisons for the local content experiment."""

from collections import defaultdict
from dataclasses import asdict, replace
from decimal import Decimal
from hashlib import sha256
from itertools import product
from uuid import UUID

from app.services.content_scoring import HISTORY_LIMIT, SERVING_POLICY, ContentPolicy

from .content_fixtures import holdout_snapshot, validation_snapshots
from .dataset import V4_SNAPSHOT_SCHEMA_VERSION, EvaluationSnapshot, canonical_json
from .metrics import calculate_metrics, quantize_metric, ratio_metric
from .models.content_based_v1 import ContentBasedV1Model
from .models.content_v2 import rank_content
from .protocol import ModelTrainingData
from .reporting import decimal_text, report_envelope, utc_timestamp
from .retrieval import replay_rankings
from .split import EvaluationSplit, UserEvaluationCase, split_snapshot

type _Rankings = dict[UUID, tuple[UUID, ...]]
_PROTOCOL = "content-v2-validation-v1"
_K = 4
_BASE = ContentPolicy()
_STRUCTURED = ContentPolicy(
    categories=True, actions=True, quantities=True, relationships=True, diversity=True
)
# Change one input at a time before evaluating interactions. The member policy
# must use the governed structure and cap families, even if a control beats it.
_CONTROLS = {
    "ingredients_title_2_to_1": _BASE,
    "inverse_frequency_only": replace(_BASE, frequency_weighted=True),
    "categories_only": replace(_BASE, categories=True),
    "actions_only": replace(_BASE, actions=True),
    "quantities_only": replace(_BASE, quantities=True),
    "relationships_only": replace(_BASE, relationships=True),
    "neutral_unsaves_only": replace(_BASE, neutral_unsaves=True),
    "omit_views_only": replace(_BASE, view_weight=0),
    "family_cap_only": replace(_BASE, diversity=True),
}


def _policies() -> dict[str, ContentPolicy]:
    # This order is the predeclared tiebreaker for validation.
    return {
        f"{weight}_{unsave}_{view}": replace(
            _STRUCTURED, frequency_weighted=weighted, neutral_unsaves=neutral, view_weight=strength
        )
        for (weight, weighted), (unsave, neutral), (view, strength) in product(
            (("ordinary", False), ("inverse", True)),
            (("neutral", True), ("negative", False)),
            (("no_views", 0), ("weak_views", 1)),
        )
    }


def _rank(
    split: EvaluationSplit, policy: ContentPolicy, *, personal_only: bool = False
) -> _Rankings:
    return {
        case.user_id: tuple(
            pick.recipe_version_id
            for pick in rank_content(split, case, policy, _K, personal_only=personal_only)
        )
        for case in split.cases
    }


def _comparators(split: EvaluationSplit) -> dict[str, _Rankings]:
    training = ModelTrainingData(split.cutoff, split.recipes, split.training_events)
    frozen = ContentBasedV1Model().fit(training, seed=0)
    return {
        "baseline-v1": {row.user_id: row.full for row in replay_rankings(split)},
        "content-v1": {
            case.user_id: frozen.rank(
                user_id=case.user_id,
                candidate_ids=case.candidate_ids,
                limit=min(_K, len(case.candidate_ids)),
            )
            for case in split.cases
        },
    }


def _summary(
    split: EvaluationSplit, cases: tuple[UserEvaluationCase, ...], orders: _Rankings
) -> dict[str, object]:
    lineage = {recipe.id: recipe.lineage_id for recipe in split.recipes}
    distinct = sum(len({lineage[i] for i in orders[case.user_id]}) for case in cases)
    missing = sum(_K - len(orders[case.user_id]) for case in cases)
    result: dict[str, object] = {
        "profiles": len(cases),
        "positives": sum(len(case.relevant_ids) for case in cases),
        "mean_distinct_families_at_4": decimal_text(ratio_metric(distinct, len(cases))),
        "unfilled_slots_at_4": missing,
    }
    for k in (1, _K):
        metrics = calculate_metrics(
            k=k, cases=cases, rankings=orders, training_events=split.training_events
        )
        result[f"ndcg_at_{k}"] = decimal_text(metrics.ndcg)
        result[f"recall_at_{k}"] = decimal_text(metrics.recall)
    return result


def _segments(split: EvaluationSplit) -> dict[str, tuple[UserEvaluationCase, ...]]:
    recipes = {recipe.id: recipe for recipe in split.recipes}
    touched: dict[UUID, set[UUID]] = defaultdict(set)
    for event in split.training_events:
        touched[event.user_id].add(event.recipe_version_id)
        if event.related_recipe_version_id is not None:
            touched[event.user_id].add(event.related_recipe_version_id)
    groups: dict[str, list[UserEvaluationCase]] = {
        key: []
        for key in ("cold", "sparse", "established", "novel_family", "related_family", "revision")
    }
    for case in split.cases:
        history = touched[case.user_id]
        size = len(history)
        groups["cold" if not size else "sparse" if size <= 2 else "established"].append(case)
        known = {recipes[key].lineage_id for key in history}
        related = frozenset(i for i in case.relevant_ids if recipes[i].lineage_id in known)
        revisions = frozenset(
            i for i in case.relevant_ids if recipes[i].relation_kind == "revision"
        )
        # Slice labels, never the competing candidate list or the original ranking.
        for segment, labels in (
            ("novel_family", case.relevant_ids - related),
            ("related_family", related),
            ("revision", revisions),
        ):
            if labels:
                groups[segment].append(replace(case, relevant_ids=labels))
    return {"all": split.cases, **{key: tuple(rows) for key, rows in groups.items()}}


def _provenance(snapshot: EvaluationSnapshot) -> dict[str, object]:
    if snapshot.schema_version != V4_SNAPSHOT_SCHEMA_VERSION:
        raise ValueError("content study requires v4 cutoff eligibility")
    return {"sha256": snapshot.sha256, "cutoff": utc_timestamp(snapshot.cutoff)}


def _validate(
    folds: tuple[EvaluationSnapshot, ...],
) -> tuple[ContentPolicy, dict[str, object]]:
    options = _policies()
    totals = dict.fromkeys(options, Decimal(0))
    comparisons: list[dict[str, object]] = []
    for fold in folds:
        provenance = _provenance(fold)
        split = split_snapshot(fold)
        scores = {
            name: _summary(split, split.cases, orders)
            for name, orders in _comparators(split).items()
        }
        for name, policy in (_CONTROLS | options).items():
            scores[name] = _summary(split, split.cases, _rank(split, policy))
            if name in options:
                totals[name] += Decimal(str(scores[name]["ndcg_at_4"]))
        comparisons.append({**provenance, "results": scores})
    winner = max(totals, key=totals.__getitem__)
    return options[winner], {
        "folds": comparisons,
        "selection": "Highest mean NDCG@4 across validation cutoffs among structured policies.",
        "tie_order": list(options),
        "mean_ndcg_at_4": {
            key: decimal_text(quantize_metric(score / len(folds))) for key, score in totals.items()
        },
        "selected": winner,
    }


def _holdout(snapshot: EvaluationSnapshot, policy: ContentPolicy) -> dict[str, object]:
    provenance = _provenance(snapshot)
    split = split_snapshot(snapshot)
    rankings = {
        **_comparators(split),
        "content-v2": _rank(split, policy),
        "without_family_cap": _rank(split, replace(policy, diversity=False)),
        "with_explanation_filter": _rank(split, policy, personal_only=True),
        "baseline_with_explanation_filter": {
            row.user_id: row.full for row in replay_rankings(split, personal_only=True)
        },
    }
    results = {
        segment: {name: _summary(split, cases, order) for name, order in rankings.items()}
        for segment, cases in _segments(split).items()
    }
    # Paired outcomes expose how many cooks drive an aggregate difference.
    paired = {"wins": 0, "ties": 0, "losses": 0}
    for case in split.cases:
        new, old = (
            calculate_metrics(
                k=_K, cases=(case,), rankings=rankings[name], training_events=split.training_events
            ).ndcg
            for name in ("content-v2", "content-v1")
        )
        if new is not None and old is not None:
            paired["wins" if new > old else "losses" if new < old else "ties"] += 1
    return {**provenance, "segments": results, "paired_ndcg_at_4_vs_content_v1": paired}


def content_study(*, validation_only: bool = False) -> dict[str, object]:
    """Freeze the reviewed policy before loading the separate holdout cohort."""

    folds = validation_snapshots()
    selected, validation = _validate(folds)
    payload: dict[str, object] = {
        "validation": validation,
        "policy": asdict(selected),
        "history_limit": HISTORY_LIMIT,
        "activation": "requires_review",
    }
    if not validation_only:
        if selected != SERVING_POLICY:
            raise ValueError("validation differs from the frozen content policy")
        final = holdout_snapshot()
        training_profiles = {e.user_id for fold in folds for e in fold.events}
        if any(e.occurred_at >= final.cutoff for fold in folds for e in fold.events) or any(
            e.user_id in training_profiles for e in final.events
        ):
            raise ValueError("holdout must be later and use separate profiles")
        payload["holdout"] = _holdout(final, selected)
    return report_envelope(
        schema_version="recipe-lab-content-study-v1",
        protocol_version=_PROTOCOL,
        status="validation_only" if validation_only else "complete",
        reason_codes=(),
        run_id=sha256(canonical_json([_PROTOCOL, payload]).encode()).hexdigest(),
        limitations=(
            "Small scripted cohorts reuse catalogs. Results cannot establish member benefit.",
            "The catalogs fit within the shortlist. This comparison measures ranking only.",
            "The explanation filter uses fictional recipes without a staple dictionary.",
        ),
        payload=payload,
    )
