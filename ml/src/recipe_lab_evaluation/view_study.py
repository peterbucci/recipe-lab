"""Predeclared comparison of browsing signals on four-card fictional shelves."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from random import Random
from typing import TypedDict
from uuid import UUID

from .adoption import DEFAULT_HYBRID_ADOPTION_POLICY
from .dataset import EvaluationSnapshot, SnapshotEvent, canonical_json
from .metrics import (
    EvaluationMetricContext,
    calculate_metrics,
    prepare_metric_context,
    quantize_metric,
)
from .reporting import report_envelope, utc_timestamp
from .split import EvaluationSplit, UserEvaluationCase, split_snapshot
from .view_fixtures import holdout_snapshot, validation_snapshots
from .view_rankings import Shelf, rank_window

_PROTOCOL = "content-view-study-v1"
_BASELINE = "baseline-v1"
# Prefer the least use of views on a tie. The baseline is a comparator, never tuned.
_POLICIES = ("ignore_views", "view_only_fallback", "weak_views")
_DRAWS = 2_000
_SEED = 346
_FROZEN_VALIDATION = "857c0e0299b4df8185f7d8ae3d06ac9696adc47827108f6f04fffb69038bf360"


class _Scores(TypedDict):
    ndcg_at_1: str
    recall_at_1: str
    ndcg_at_4: str
    recall_at_4: str
    catalog_coverage_at_4: str
    explained_slot_rate: str
    mean_distinct_families_at_4: str
    unfilled_slots: int
    missing_by_reason: dict[str, int]
    paired_vs_baseline: dict[str, object]


class _Window(TypedDict):
    cutoff: str
    sha256: str
    profiles: dict[str, int]
    segments: dict[str, dict[str, _Scores]]


def _text(value: Decimal | None) -> str:
    if value is None:
        raise ValueError("view study requires evaluable cases in every segment")
    return format(quantize_metric(value), "f")


def _segments(split: EvaluationSplit) -> dict[str, tuple[UserEvaluationCase, ...]]:
    history: dict[UUID, list[SnapshotEvent]] = defaultdict(list)
    for event in split.training_events:
        history[event.user_id].append(event)
    groups: dict[str, list[UserEvaluationCase]] = {
        name: [] for name in ("no_history", "views_only", "explicit", "conflicting")
    }
    for case in split.cases:
        events = history[case.user_id]
        if not events:
            name = "no_history"
        elif all(e.event_type == "view" for e in events):
            name = "views_only"
        elif any(e.rating_value in (1, 2) for e in events):
            name = "conflicting"
        else:
            name = "explicit"
        groups[name].append(case)
    return {"all": split.cases, **{key: tuple(cases) for key, cases in groups.items()}}


def _paired(deltas: list[Decimal]) -> dict[str, object]:
    """Resample whole paired cook differences with replacement, never individual cards."""
    size = len(deltas)
    # The metric library reports millionths. Keep those integers during resampling.
    units = [int(d * 1_000_000) for d in deltas]
    random = Random(_SEED)
    sums = sorted(sum(random.choices(units, k=size)) for _ in range(_DRAWS))
    return {
        "delta": _text(sum(deltas, Decimal(0)) / size),
        "bootstrap_95": [
            _text(Decimal(sums[i]) / (size * 1_000_000))
            for i in (_DRAWS // 40 - 1, _DRAWS * 39 // 40 - 1)
        ],
        "wins": sum(d > 0 for d in deltas),
        "ties": deltas.count(Decimal(0)),
        "losses": sum(d < 0 for d in deltas),
    }


def _scores(
    split: EvaluationSplit,
    cases: tuple[UserEvaluationCase, ...],
    shelves: dict[UUID, Shelf],
    context: EvaluationMetricContext,
) -> _Scores:
    orders = {case.user_id: shelves[case.user_id].ids for case in cases}
    one, four = (
        calculate_metrics(
            k=k,
            cases=cases,
            rankings=orders,
            training_events=split.training_events,
            context=context,
        )
        for k in (1, 4)
    )
    families = {recipe.id: recipe.lineage_id for recipe in split.recipes}
    distinct = sum(len({families[key] for key in ids}) for ids in orders.values())
    slots = 4 * len(cases)
    filled = sum(map(len, orders.values()))
    missing = {
        key: sum(getattr(shelves[c.user_id], key) for c in cases)
        for key in ("abstained", "nonpositive", "unexplained", "family_limited", "exhausted")
    }
    if filled + sum(missing.values()) != slots or four.evaluated_users != len(cases):
        raise ValueError("incomplete personalised shelf accounting")
    return _Scores(
        ndcg_at_1=_text(one.ndcg),
        recall_at_1=_text(one.recall),
        ndcg_at_4=_text(four.ndcg),
        recall_at_4=_text(four.recall),
        catalog_coverage_at_4=_text(four.coverage),
        explained_slot_rate=_text(Decimal(filled) / slots),
        mean_distinct_families_at_4=_text(Decimal(distinct) / len(cases)),
        unfilled_slots=slots - filled,
        missing_by_reason=missing,
        paired_vs_baseline={},
    )


def _window(snapshot: EvaluationSnapshot, *, paired: bool) -> _Window:
    split = split_snapshot(snapshot)
    segments = _segments(split)
    context = prepare_metric_context(split.training_events)
    shelves = rank_window(split)
    scores = {
        name: {key: _scores(split, cases, rows, context) for key, rows in shelves.items()}
        for name, cases in segments.items()
    }
    if paired:
        # Calculate each user's scores once, preserving the same order for every model.
        individual = {
            key: {
                c.user_id: calculate_metrics(
                    k=4,
                    cases=(c,),
                    rankings={c.user_id: rows[c.user_id].ids},
                    training_events=split.training_events,
                    context=context,
                )
                for c in split.cases
            }
            for key, rows in shelves.items()
        }
        for name, cases in segments.items():
            for policy in _POLICIES:
                for metric in ("ndcg", "recall"):
                    diffs = [
                        getattr(individual[policy][c.user_id], metric)
                        - getattr(individual[_BASELINE][c.user_id], metric)
                        for c in cases
                    ]
                    scores[name][policy]["paired_vs_baseline"][metric + "_at_4"] = _paired(diffs)
    return _Window(
        cutoff=utc_timestamp(snapshot.cutoff),
        sha256=snapshot.sha256,
        profiles={key: len(cases) for key, cases in segments.items()},
        segments=scores,
    )


def _no_conflict_loss(candidate: _Scores, reference: _Scores) -> bool:
    return Decimal(candidate["ndcg_at_4"]) >= Decimal(reference["ndcg_at_4"]) and Decimal(
        candidate["recall_at_4"]
    ) >= Decimal(reference["recall_at_4"])


def _validate_windows(windows: tuple[EvaluationSnapshot, ...]) -> None:
    seen: set[UUID] = set()
    for index, window in enumerate(windows):
        people = {e.user_id for e in window.events}
        if seen & people:
            raise ValueError("study windows must use separate fictional cooks")
        if index and (
            windows[index - 1].cutoff >= window.cutoff
            or max(e.occurred_at for e in windows[index - 1].events)
            >= min(e.occurred_at for e in window.events)
        ):
            raise ValueError("each window must start after the preceding window's outcomes")
        seen.update(people)


def _selection(folds: list[_Window]) -> tuple[str, dict[str, object]]:
    allowed = [
        policy
        for policy in _POLICIES
        if all(
            _no_conflict_loss(group[policy], group["ignore_views"])
            for group in (fold["segments"]["conflicting"] for fold in folds)
        )
    ]
    means = {
        key: sum((Decimal(f["segments"]["all"][key]["ndcg_at_4"]) for f in folds), Decimal(0))
        / len(folds)
        for key in _POLICIES
    }
    selected = max(allowed, key=means.__getitem__)
    return selected, {
        "selected": selected,
        "tie_order": list(_POLICIES),
        "eligible": allowed,
        "mean_ndcg_at_4": {key: _text(score) for key, score in means.items()},
        "rule": (
            "Highest mean validation NDCG@4 with no loss of conflicting-group NDCG@4 "
            "or recall@4 against ignoring views in either window."
        ),
        "folds": folds,
    }


def _criteria(window: _Window, selected: str) -> dict[str, bool]:
    """Borrow numeric thresholds from the offline scorecard without activating any model."""
    limits = DEFAULT_HYBRID_ADOPTION_POLICY
    overall = window["segments"]["all"]
    conflicts = window["segments"]["conflicting"]
    new, old = overall[selected], overall[_BASELINE]
    return {
        "sufficient_profiles": window["profiles"]["all"] >= limits.minimum_evaluated_users,
        "ndcg_at_4_lift": Decimal(new["ndcg_at_4"]) - Decimal(old["ndcg_at_4"])
        >= limits.minimum_primary_ndcg_lift,
        "no_ndcg_at_1_loss": Decimal(new["ndcg_at_1"]) >= Decimal(old["ndcg_at_1"]),
        "no_recall_at_1_loss": Decimal(new["recall_at_1"]) >= Decimal(old["recall_at_1"]),
        "no_recall_at_4_loss": Decimal(new["recall_at_4"]) >= Decimal(old["recall_at_4"]),
        "catalog_coverage": Decimal(old["catalog_coverage_at_4"])
        - Decimal(new["catalog_coverage_at_4"])
        <= limits.maximum_coverage_regression,
        "explained_slots": Decimal(old["explained_slot_rate"]) - Decimal(new["explained_slot_rate"])
        <= limits.maximum_coverage_regression,
        "conflicting_vs_baseline": _no_conflict_loss(conflicts[selected], conflicts[_BASELINE]),
        "conflicting_vs_ignore": _no_conflict_loss(conflicts[selected], conflicts["ignore_views"]),
    }


def view_study(*, validation_only: bool = False) -> dict[str, object]:
    """Use only fixed fictional data. Lock all validation results before loading the holdout."""
    snapshots = validation_snapshots()
    if len(snapshots) != 2:
        raise ValueError("two validation windows are required")
    _validate_windows(snapshots)
    selected, validation = _selection([_window(s, paired=False) for s in snapshots])
    lock = sha256(canonical_json([_PROTOCOL, validation]).encode()).hexdigest()
    payload: dict[str, object] = {
        "validation": validation,
        "validation_sha256": lock,
        "activation": "keep_baseline_v1",
    }
    if not validation_only:
        if lock != _FROZEN_VALIDATION:
            raise ValueError("validation differs from the frozen view study")
        final = holdout_snapshot()
        _validate_windows((*snapshots, final))
        holdout = _window(final, paired=True)
        checks = _criteria(holdout, selected)
        payload.update(
            holdout=holdout,
            relevance_checks=checks,
            relevance_passed=all(checks.values()),
            paired_bootstrap={"seed": _SEED, "draws": _DRAWS, "unit": "cook"},
        )
    return report_envelope(
        schema_version="recipe-lab-view-study-v1",
        protocol_version=_PROTOCOL,
        status="validation_only" if validation_only else "complete",
        reason_codes=(),
        limitations=(
            "Scripted outcomes and cook-level intervals describe only these synthetic scenarios.",
            "Full eligible catalogs fit the shortlist. Measure serving latency separately.",
        ),
        run_id=sha256(canonical_json([_PROTOCOL, payload]).encode()).hexdigest(),
        payload=payload,
    )
