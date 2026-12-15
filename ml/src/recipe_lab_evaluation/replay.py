"""Compare full and bounded baseline retrieval with labels held outside the scorer."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from uuid import UUID

from app.services.recommendation_scoring import MAX_RECOMMENDATIONS

from .dataset import (
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    SnapshotValidationError,
    canonical_json,
    validate_snapshot,
)
from .metrics import calculate_metrics, prepare_metric_context, ratio_metric
from .models.baseline_v1 import BaselineV1Model
from .report import metrics_document
from .reporting import decimal_text, report_envelope, utc_timestamp
from .retrieval import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_PROFILE_LIMIT,
    PERSONALIZED_LANE_DIVISOR,
    RANK_LIMIT,
    SHORTLIST_POLICY,
    ReplayRanking,
    replay_rankings,
)
from .split import EvaluationSplit, split_snapshot

_PROTOCOL = "current-edition-retrieval-replay-v1"
_KS = (1, 4)


def _comparison(split: EvaluationSplit, rankings: dict[UUID, ReplayRanking]) -> dict[str, object]:
    context = prepare_metric_context(split.training_events)
    shortlist_hits = sum(
        len(case.relevant_ids.intersection(rankings[case.user_id].shortlist))
        for case in split.cases
    )
    relevant = split.counts.eligible_relevant_items
    result: dict[str, object] = {
        "counts": asdict(split.counts),
        "shortlist_hits": shortlist_hits,
        "shortlist_recall": decimal_text(ratio_metric(shortlist_hits, relevant)),
    }
    for name, orders in (
        ("full", {user: ranking.full for user, ranking in rankings.items()}),
        ("bounded", {user: ranking.bounded for user, ranking in rankings.items()}),
    ):
        # Both arms share the full unseen catalog denominator, even after retrieval misses.
        result[name] = [
            metrics_document(
                calculate_metrics(
                    k=k,
                    cases=split.cases,
                    rankings=orders,
                    training_events=split.training_events,
                    context=context,
                )
            )
            for k in _KS
        ]
    return result


def replay_report(snapshot: EvaluationSnapshot) -> dict[str, object]:
    """Return a reproducible aggregate report without identities, titles or histories."""

    if snapshot.schema_version != V4_SNAPSHOT_SCHEMA_VERSION:
        raise SnapshotValidationError("retrieval replay requires snapshot v4 eligibility")
    snapshot = validate_snapshot(snapshot)
    exact = split_snapshot(snapshot)
    stable = split_snapshot(snapshot, relevance="stable_recipe")
    # Every exact hit is also a stable hit. Score each profile only once, including
    # profiles whose only positive is attached to an edition published after cutoff.
    rankings = {ranking.user_id: ranking for ranking in replay_rankings(stable)}
    metadata = BaselineV1Model.metadata
    parameters = {
        "strategy": metadata.model_id,
        "model_version": metadata.version,
        "scoring": dict(metadata.parameters),
        "ks": list(_KS),
        "shortlist_policy": SHORTLIST_POLICY,
        "candidate_limit": DEFAULT_CANDIDATE_LIMIT,
        "profile_limit": DEFAULT_PROFILE_LIMIT,
        "reserved_slots": MAX_RECOMMENDATIONS,
        "personalized_lane_divisor": PERSONALIZED_LANE_DIVISOR,
        "rank_limit": RANK_LIMIT,
        "shortlist_order": (
            "Overlap lane orders by distinct ingredient overlap descending. Both lanes then "
            "use descending global score, lowercased trimmed title, trimmed title, version, UUID."
        ),
        "ranking_order": (
            "Descending score, ingredient similarity and global score, then casefolded trimmed "
            "title, trimmed title, version, UUID."
        ),
        "relevance": "Latest active save, latest rating >= 4 or adaptation source per edition.",
    }
    provenance = {
        "snapshot_schema": snapshot.schema_version,
        "snapshot_sha256": snapshot.sha256,
        "eligibility_policy": snapshot.eligibility_policy_version,
        "cutoff": utc_timestamp(snapshot.cutoff),
        "protocol": _PROTOCOL,
        "parameters": parameters,
    }
    # The source hash binds input limitations without echoing free text in the report.
    return report_envelope(
        schema_version="recipe-lab-retrieval-replay-report-v1",
        protocol_version=_PROTOCOL,
        run_id=hashlib.sha256(canonical_json(provenance).encode("utf-8")).hexdigest(),
        status="complete" if rankings else "insufficient_data",
        reason_codes=() if rankings else ("no_eligible_positive_labels",),
        limitations=(
            "Synthetic replay cannot establish benefit to real cooks or recover missing history.",
            "Only known current editions are eligible. Historical features may be incomplete.",
            "Replay assumes complete synthetic interaction histories and excludes private "
            "dismissals and the Home explanation filter.",
            "Title comparisons use Unicode ordering, which can differ from database collation.",
        ),
        payload={
            "provenance": provenance,
            "population": {
                "current_recipes": len(snapshot.eligibility),
                "eligible_current_recipes": stable.counts.available_recipes,
                "readable_training_editions": len(stable.recipes),
                "minimum_unseen": min((len(c.candidate_ids) for c in stable.cases), default=0),
                "maximum_shortlist": max((len(r.shortlist) for r in rankings.values()), default=0),
            },
            "exact_edition": _comparison(exact, rankings),
            "stable_recipe": _comparison(stable, rankings),
        },
    )
