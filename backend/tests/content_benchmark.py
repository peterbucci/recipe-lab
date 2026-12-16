"""Profile the local content-v2 member route in a disposable PostgreSQL schema.

Run from backend with python -m tests.content_benchmark. The shortlist experiment
patches one process-local budget, so only run this as a standalone command.
"""

import argparse
import json
import math
import os
import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid5

from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, insert, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import (
    PreferenceEvent,
    Recipe,
    RecipeEdition,
    RecipeIngredient,
    RecipeLineage,
    RecipeSave,
    RecipeVersion,
    RecipeVersionPublication,
)
from app.repositories import content_recommendations as content
from app.repositories import recommendations
from app.seeds import load_bundled_catalog, seed_catalog
from app.seeds.identifiers import seed_uuid
from app.seeds.schema import SeedCatalog
from app.services import member_recommendations as member
from app.services.content_scoring import HISTORY_LIMIT, SERVING_POLICY, score_content
from app.testing.recommendation_fixtures import seed_recommendation_examples
from tests.application import application_with_database
from tests.conftest import isolated_postgres_engine, make_alembic_config
from tests.member_session import authenticate_client, create_member_credentials
from tests.recommendation_support import set_recommendation_choices

_BUDGETS = {"serving": 2_000, "bounded": 512}
_SEED = 330267
_TARGET_MS = 300
type _Order = tuple[tuple[UUID, str], ...]


def _database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url or url != os.getenv("DATABASE_URL"):
        raise ValueError("Set matching DATABASE_URL and TEST_DATABASE_URL for the test database.")
    parsed = make_url(url)
    if (
        parsed.drivername != "postgresql+psycopg"
        or parsed.host not in {"localhost", "127.0.0.1", "::1"}
        or not (parsed.database or "").endswith("_test")
        or parsed.query
        or os.getenv("PGHOSTADDR")
        or os.getenv("PGSERVICE")
        or get_settings().http.environment == "production"
        or get_settings().sandbox.enabled
    ):
        raise ValueError("Use a loopback PostgreSQL _test database outside production and sandbox.")
    return url


def _key(name: str) -> UUID:
    return uuid5(NAMESPACE_URL, "https://example.invalid/recipe-lab-benchmark/" + name)


def _expand(engine: Engine, actor: UUID, catalog: SeedCatalog) -> None:
    """Reproduce the earlier 3,050-original stress workload and 1,000 touched editions."""
    dataset = catalog.metadata.dataset_id
    author = seed_uuid(dataset, "user", "catalog-author")
    ingredients = [
        (seed_uuid(dataset, "ingredient", item.key), item.canonical_name)
        for item in catalog.ingredients
    ]
    rng = random.Random(_SEED)
    ids = [_key(f"version-{i}") for i in range(3_050)]
    rows = [(key, _key(f"lineage-{i}")) for i, key in enumerate(ids)]
    with engine.begin() as db:
        db.execute(
            insert(RecipeLineage),
            [dict(id=lineage, created_by_user_id=author) for _, lineage in rows],
        )
        db.execute(
            insert(RecipeVersion),
            [
                dict(
                    id=key,
                    lineage_id=lineage,
                    version_number=1,
                    created_by_user_id=author,
                    title=f"Stress recipe {i}",
                    servings=2,
                )
                for i, (key, lineage) in enumerate(rows)
            ],
        )
        db.execute(
            insert(RecipeIngredient),
            [
                dict(
                    recipe_version_id=key,
                    display_order=position,
                    ingredient_id=ingredient,
                    name=name,
                    measure_mode="unspecified",
                )
                for key in ids
                for position, (ingredient, name) in enumerate(rng.sample(ingredients, 7))
            ],
        )
        db.execute(
            insert(RecipeVersionPublication),
            [
                dict(
                    recipe_version_id=key,
                    actor_user_id=author,
                    state_changed_by_user_id=author,
                    state="published",
                )
                for key in ids
            ],
        )
        db.execute(
            insert(Recipe),
            [
                dict(
                    id=key,
                    lineage_id=lineage,
                    current_recipe_version_id=key,
                    attributed_author_user_id=author,
                    owner_user_id=author,
                )
                for key, lineage in rows
            ],
        )
        db.execute(
            insert(RecipeEdition),
            [
                dict(
                    recipe_id=key,
                    recipe_version_id=key,
                    lineage_id=lineage,
                    edition_number=1,
                    relation_kind="original",
                    attributed_author_user_id=author,
                )
                for key, lineage in rows
            ],
        )
        db.execute(
            insert(PreferenceEvent),
            [dict(user_id=actor, recipe_version_id=key, event_type="view") for key in ids[:999]],
        )
        db.execute(
            insert(RecipeSave), [dict(user_id=actor, recipe_version_id=key) for key in ids[:47]]
        )


@dataclass
class _Reading:
    elapsed_ns: int = 0
    sql: int = 0


@dataclass
class _Sample:
    statements: int = 0
    readings: dict[str, _Reading] = field(default_factory=dict)

    def count(self, *args: object) -> None:
        self.statements += 1

    @contextmanager
    def measure(self, stage: str) -> Iterator[None]:
        start, before = perf_counter_ns(), self.statements
        yield
        elapsed = perf_counter_ns() - start
        # History and candidate features are hydrated in two independent batches.
        reading = self.readings.setdefault(stage, _Reading())
        reading.elapsed_ns += elapsed
        reading.sql += self.statements - before

    def timed[**P, T](self, stage: str, function: Callable[P, T]) -> Callable[P, T]:
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
            with self.measure(stage):
                return function(*args, **kwargs)

        return wrapped


def _request(engine: Engine, client: TestClient, expected: _Order) -> _Sample:
    sample = _Sample()
    event.listen(engine, "after_cursor_execute", sample.count)
    try:
        with (
            patch.object(
                recommendations,
                "load_recommendation_shortlist",
                sample.timed("retrieval", recommendations.load_recommendation_shortlist),
            ),
            patch.object(
                content, "_load_features", sample.timed("hydration", content._load_features)
            ),
            patch.object(member, "score_content", sample.timed("scoring", score_content)),
            sample.measure("request"),
        ):
            response = client.get("/api/my/recommendations", params={"limit": 4})
    finally:
        event.remove(engine, "after_cursor_execute", sample.count)
    body = response.raise_for_status().json()
    if body["mode"] != "for_you" or body["strategy"] != "content-v2":
        raise RuntimeError("The synthetic member did not receive content-v2 suggestions.")
    actual = tuple((UUID(row["recipe"]["id"]), row["reason_code"]) for row in body["items"])
    if actual != expected:
        raise RuntimeError("A measured request changed the direct ranking or its explanations.")
    return sample


@dataclass(frozen=True)
class _Ranking:
    candidates: int
    history: int
    order: _Order


def _direct(engine: Engine, actor: UUID, budget: int) -> _Ranking:
    # Recompute rather than truncating scores: ingredient frequencies depend on the pool.
    with (
        patch.object(recommendations, "MAX_RECOMMENDATION_CANDIDATES", budget),
        Session(engine) as session,
    ):
        data = content.load_content_data(session, actor, SERVING_POLICY)
    picks = score_content(
        data.candidates,
        data.history,
        4,
        policy=SERVING_POLICY,
        personal_only=True,
        staple_ingredient_ids=data.staple_ingredient_ids,
    )
    return _Ranking(
        len(data.candidates),
        len(data.history),
        tuple((pick.recipe_version_id, pick.reason_code) for pick in picks if pick.reason_code),
    )


def _summary(samples: list[_Sample], stage: str) -> dict[str, object]:
    readings = [sample.readings[stage] for sample in samples]
    times = sorted(reading.elapsed_ns for reading in readings)
    statements = [reading.sql for reading in readings]
    p95 = times[math.ceil(len(times) * 0.95) - 1]
    result: dict[str, object] = {
        "p50_ms": round(median(times) / 1e6, 3),
        "p95_ms": round(p95 / 1e6, 3),
        "sql_min": min(statements),
        "sql_max": max(statements),
    }
    if stage == "request":
        result["within_target"] = p95 <= _TARGET_MS * 1_000_000
    return result


def _parity(order: _Order, reference: _Order) -> dict[str, object]:
    ids = tuple(key for key, _ in order)
    other = tuple(key for key, _ in reference)
    return {
        "same_order": ids == other,
        "same_order_and_reasons": order == reference,
        "shared_cards": len(set(ids) & set(other)),
    }


def _scenario(
    engine: Engine, client: TestClient, actor: UUID, samples: int, warmups: int
) -> dict[str, object]:
    with engine.begin() as db:
        # Name only the tables inside the disposable search path. Never ANALYZE the database.
        for table in db.dialect.get_table_names(db):
            db.exec_driver_sql("ANALYZE " + db.dialect.identifier_preparer.quote(table))
        versions = db.scalar(select(func.count()).select_from(RecipeVersion))
    if not versions:
        raise RuntimeError("Missing synthetic catalog.")
    full = _direct(engine, actor, versions + HISTORY_LIMIT + 1)
    direct = {key: _direct(engine, actor, budget) for key, budget in _BUDGETS.items()}
    for key, ranking in direct.items():
        if ranking.history != full.history or ranking.candidates != min(
            full.candidates, _BUDGETS[key] - full.history
        ):
            raise RuntimeError("The shortlist did not respect the shared history budget.")

    records: dict[str, list[_Sample]] = {key: [] for key in direct}
    for index in range(warmups + samples):
        # Pair consecutive requests and alternate the first treatment to reduce time-order bias.
        for key in list(direct) if index % 2 == 0 else list(reversed(direct)):
            with patch.object(recommendations, "MAX_RECOMMENDATION_CANDIDATES", _BUDGETS[key]):
                sample = _request(engine, client, direct[key].order)
            if index >= warmups:
                records[key].append(sample)
    return {
        "versions": versions,
        "history_hydrated": full.history,
        "eligible_candidates": full.candidates,
        "full_cards": len(full.order),
        "budgets": {
            key: {
                "version_budget": _BUDGETS[key],
                "candidates_hydrated": ranking.candidates,
                "returned": len(ranking.order),
                "vs_full": _parity(ranking.order, full.order),
                "vs_serving": _parity(ranking.order, direct["serving"].order),
                "stages": {
                    stage: _summary(records[key], stage)
                    for stage in ("retrieval", "hydration", "scoring", "request")
                },
            }
            for key, ranking in direct.items()
        },
    }


def benchmark(*, samples: int, warmups: int) -> dict[str, object]:
    if not 1 <= samples <= 100 or not 0 <= warmups <= 10:
        raise ValueError("Use 1–100 samples and 0–10 warmups per budget.")
    if recommendations.MAX_RECOMMENDATION_CANDIDATES != _BUDGETS["serving"]:
        raise ValueError("Run with the default serving candidate budget.")
    url = _database_url()
    settings = Settings(
        database_url=url,
        app_environment="local",
        sandbox_enabled=False,
        auth_allowed_origins="http://localhost:3000",
        member_recommendations_enabled=True,
        member_recommendation_strategy="content-v2",
        recommendation_collection_enabled=False,
    )
    with isolated_postgres_engine(url) as engine:
        config = make_alembic_config()
        with engine.begin() as db:
            config.attributes["connection"] = db
            command.upgrade(config, "head")
        catalog = load_bundled_catalog()
        with Session(engine) as session, session.begin():
            seed_catalog(session, catalog)
            anchor, _ = seed_recommendation_examples(session)
        member_session = create_member_credentials(engine, user_id=_key("alice"))
        actor = member_session.user_id
        with (
            application_with_database(engine, expire_on_commit=False) as app,
            TestClient(app) as client,
        ):
            app.dependency_overrides[get_settings] = lambda: settings
            authenticate_client(client, member_session)
            set_recommendation_choices(client)
            client.put(
                f"/api/recipes/{anchor}/save", headers={"Idempotency-Key": str(_key("save"))}
            ).raise_for_status()
            small = _scenario(engine, client, actor, samples, warmups)
            _expand(engine, actor, catalog)
            large = _scenario(engine, client, actor, samples, warmups)
    return {
        "protocol": "content-v2-local-latency-v1",
        "seed": _SEED,
        "samples_per_budget": samples,
        "warmups_per_budget": warmups,
        "target_request_p95_ms": _TARGET_MS,
        "small": small,
        "large": large,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--warmups", type=int, default=3)
    args = parser.parse_args()
    print(
        json.dumps(benchmark(samples=args.samples, warmups=args.warmups), sort_keys=True, indent=2)
    )
