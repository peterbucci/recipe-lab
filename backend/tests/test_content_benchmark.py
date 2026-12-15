"""Deterministic checks for the isolated latency protocol. Timings are never a CI gate."""

import json
from uuid import UUID

import pytest

from app.repositories import recommendations
from tests import content_benchmark as bench

_LOCAL = "postgresql+psycopg://127.0.0.1/recipe_lab_test"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://example.invalid/lab_test",
        "postgresql+psycopg://localhost/recipe_lab",
        _LOCAL + "?host=example.invalid",
        "sqlite:///lab_test",
    ],
)
def test_benchmark_rejects_nonlocal_or_non_test_urls(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValueError, match="loopback"):
        bench._database_url()


def test_benchmark_requires_explicit_matching_urls_without_host_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", _LOCAL)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="matching"):
        bench._database_url()
    monkeypatch.setenv("DATABASE_URL", _LOCAL)
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")
    with pytest.raises(ValueError, match="loopback"):
        bench._database_url()


def test_request_percentiles_use_nearest_rank_and_compare_unrounded_latency() -> None:
    samples = [
        bench._Sample(readings={"request": bench._Reading(i * 1_000_000 + 1, 12)})
        for i in range(282, 302)
    ]
    assert bench._summary(samples, "request") == {
        "p50_ms": 291.5,
        "p95_ms": 300.0,
        "sql_min": 12,
        "sql_max": 12,
        "within_target": False,
    }


def test_parity_requires_the_same_order_and_explanations() -> None:
    first = (UUID(int=1), "similar_saved")
    second = (UUID(int=2), "similar_viewed")
    reference = (first, second)
    reversed_order = bench._parity((second, first), reference)
    assert reversed_order["shared_cards"] == 2 and not reversed_order["same_order"]
    changed_reason = bench._parity((first, (second[0], "similar_saved")), reference)
    assert changed_reason["same_order"] and not changed_reason["same_order_and_reasons"]


def test_real_route_uses_an_isolated_schema_and_reports_only_aggregates() -> None:
    try:
        bench._database_url()
    except ValueError as error:
        pytest.skip(str(error))
    budget = recommendations.MAX_RECOMMENDATION_CANDIDATES
    report = bench.benchmark(samples=1, warmups=0)
    assert recommendations.MAX_RECOMMENDATION_CANDIDATES == budget
    text = json.dumps(report)
    assert str(bench._key("alice")) not in text and "receipt" not in text
    small, large = report["small"], report["large"]
    assert isinstance(small, dict) and isinstance(large, dict)
    assert small["history_hydrated"] == 1
    assert small["budgets"]["bounded"]["vs_full"]["same_order_and_reasons"]
    assert large["history_hydrated"] == 48
    assert large["budgets"]["serving"]["candidates_hydrated"] == 1_952
    assert large["budgets"]["bounded"]["candidates_hydrated"] == 464
    for result in large["budgets"].values():
        stages = result["stages"]
        assert stages["retrieval"]["sql_min"] > 0
        assert stages["hydration"]["sql_min"] > 0
        assert stages["scoring"]["sql_max"] == 0
        assert stages["request"]["sql_min"] > stages["hydration"]["sql_max"]
