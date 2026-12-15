"""PostgreSQL boundaries for local aggregate reporting and exposure retention."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import recommendation_experiment as cli
from app.core.config import MemberRecommendationStrategy, Settings
from app.models import PreferenceEvent, RecommendationExposure, RecommendationSettings, User
from app.repositories.recommendation_pilot import experiment_report, purge_expired_exposures
from app.seeds.identifiers import seed_uuid
from tests.database import session_with_outer_rollback

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
START = NOW - timedelta(days=31)
TICK = timedelta(microseconds=1)
ALICE, BOB = uuid4(), uuid4()
CAKE = seed_uuid("recipe-lab-demo-v1", "recipe-version", "carrot-walnut-snack-cake-v1")
OTHER = seed_uuid("recipe-lab-demo-v1", "recipe-version", "tomato-basil-spaghetti-v1")
ZERO = dict(displays=0, views=0, saves=0, high_ratings=0, forks=0)


@pytest.fixture
def pilot(seeded_api_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    with session_with_outer_rollback(seeded_api_engine) as session:
        for actor in (ALICE, BOB):
            session.add(User(id=actor, email=f"{actor}@example.test", display_name="Pilot"))
        session.flush()
        for actor in (ALICE, BOB):
            session.add(
                RecommendationSettings(
                    user_id=actor,
                    personalized=True,
                    track_displays=True,
                    contribute=True,
                    contribution_since=START,
                    updated_at=START,
                )
            )
        session.flush()
        settings = Settings(
            app_environment="local",
            member_recommendations_enabled=True,
            recommendation_collection_enabled=True,
        )
        monkeypatch.setattr(cli, "get_settings", lambda: settings)
        monkeypatch.setattr(cli, "utc_now", lambda: NOW)
        factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
        monkeypatch.setattr(cli, "SessionLocal", factory)
        yield session


def _display(
    when: datetime, strategy: str = "baseline-v1", actor: UUID = ALICE
) -> RecommendationExposure:
    return RecommendationExposure(
        user_id=actor,
        receipt_id=uuid4(),
        position=0,
        recipe_version_id=CAKE,
        strategy=strategy,
        artifact_version=strategy,
        policy="local-v1",
        contribute=True,
        displayed_at=when,
    )


def _action(kind: str, when: datetime, **values: object) -> PreferenceEvent:
    return PreferenceEvent(
        user_id=values.pop("user_id", ALICE),
        recipe_version_id=values.pop("recipe_version_id", CAKE),
        event_type=kind,
        occurred_at=when,
        **values,
    )


def test_report_counts_each_position_once_per_action_for_latest_strategy(
    pilot: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    first = NOW - timedelta(minutes=4)
    second = NOW - timedelta(minutes=2)
    pilot.add_all(
        [
            _display(first),
            _display(second, "featured-v1"),
            _action("view", first),
            _action("view", first + TICK),
            _action("save", first, saved_value=False),
            _action("rating", first, rating_value=3),
            _action("rating", first, rating_value=None),
            _action("save", second, saved_value=True),
            _action("save", NOW, saved_value=True),
            _action("rating", second, rating_value=4),
            _action("rating", second, rating_value=5),
            _action("fork", NOW, related_recipe_version_id=OTHER, request_fingerprint="a" * 64),
        ]
    )
    pilot.flush()
    assert cli.main(["report"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "baseline-v1": dict(ZERO, displays=1, views=1),
        "featured-v1": dict(ZERO, displays=1, saves=1, high_ratings=1, forks=1),
    }


def test_content_strategy_attribution_survives_rollback_without_crediting_the_baseline(
    pilot: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        recommendation_collection_enabled=True,
        member_recommendation_strategy="content-v2",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["report"]) == 0
    assert json.loads(capsys.readouterr().out)["content-v2"] == ZERO
    pilot.add_all(
        [
            _display(NOW - timedelta(minutes=3)),
            _display(NOW - timedelta(minutes=2), "content-v2"),
            _action("view", NOW - timedelta(minutes=2)),
            _display(NOW - timedelta(minutes=1), "featured-v1"),
            _action("save", NOW, saved_value=True),
        ]
    )
    pilot.flush()
    settings.member_recommendation_strategy = "baseline-v1"
    assert cli.main(["report"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "baseline-v1": dict(ZERO, displays=1),
        "content-v2": dict(ZERO, displays=1, views=1),
        "featured-v1": dict(ZERO, displays=1, saves=1),
    }


def test_content_migration_preserves_existing_rows_and_refuses_lossy_downgrade(
    pilot: Session, alembic_config: Config
) -> None:
    # DDL stays inside this fixture's outer rollback transaction.
    alembic_config.attributes["connection"] = pilot.connection()
    original = _display(NOW)
    pilot.add(original)
    pilot.flush()
    command.downgrade(alembic_config, "20261214_0038")
    with pytest.raises(IntegrityError), pilot.begin_nested():
        pilot.add(_display(NOW, "content-v2"))
        pilot.flush()

    command.upgrade(alembic_config, "20261214_0039")
    mislabeled = _display(NOW, "content-v2")
    mislabeled.artifact_version = "baseline-v1"
    with pytest.raises(IntegrityError), pilot.begin_nested():
        pilot.add(mislabeled)
        pilot.flush()
    content = _display(NOW, "content-v2")
    pilot.add(content)
    pilot.flush()
    with pytest.raises(RuntimeError, match="content-v2 displays are retained"):
        command.downgrade(alembic_config, "20261214_0038")
    assert dict(
        pilot.execute(
            select(RecommendationExposure.id, RecommendationExposure.strategy).where(
                RecommendationExposure.user_id == ALICE
            )
        )
        .tuples()
        .all()
    ) == {original.id: "baseline-v1", content.id: "content-v2"}


def test_attribution_is_half_open_exact_and_never_looks_into_the_future(pilot: Session) -> None:
    first = NOW - timedelta(hours=1)
    end = first + timedelta(minutes=15)
    pilot.add_all(
        [
            _display(first),
            _action("view", first - TICK),
            _action("save", end - TICK, saved_value=True),
            _action("rating", end, rating_value=4),
            _action("view", first, user_id=BOB),
            _action("view", first, recipe_version_id=OTHER),
            _display(NOW, "featured-v1"),
            _action("view", NOW + TICK),
        ]
    )
    assert experiment_report(pilot, NOW) == {
        "baseline-v1": dict(ZERO, displays=1, saves=1),
        "featured-v1": dict(ZERO, displays=1),
    }


def test_report_breaks_display_ties_once_across_strategies(pilot: Session) -> None:
    first = _display(NOW)
    second = _display(NOW, "featured-v1")
    first.id, second.id = UUID(int=1), UUID(int=2)
    pilot.add_all([first, second, _action("view", NOW)])
    assert experiment_report(pilot, NOW) == {
        "baseline-v1": dict(ZERO, displays=1),
        "featured-v1": dict(ZERO, displays=1, views=1),
    }


def test_report_requires_current_consent_and_eligible_displays(pilot: Session) -> None:
    cutoff = NOW - timedelta(days=30)
    private = _display(NOW)
    private.contribute = False
    pilot.add_all(
        [
            _display(cutoff),
            _display(cutoff + TICK),
            _display(NOW + TICK),
            private,
            _display(NOW, actor=BOB),
        ]
    )
    assert experiment_report(pilot, NOW)["baseline-v1"] == dict(ZERO, displays=2)
    choices = pilot.get(RecommendationSettings, ALICE)
    bob = pilot.get(User, BOB)
    assert choices and bob
    bob.status = "suspended"
    choices.updated_at = NOW
    assert experiment_report(pilot, NOW)["baseline-v1"] == ZERO
    pilot.add(_display(NOW))
    assert experiment_report(pilot, NOW)["baseline-v1"] == dict(ZERO, displays=1)
    choices.track_displays = False
    choices.updated_at = START
    assert experiment_report(pilot, NOW)["baseline-v1"] == ZERO
    choices.personalized = False
    choices.updated_at = START + TICK
    assert experiment_report(pilot, NOW)["baseline-v1"] == ZERO
    choices.personalized = True
    choices.track_displays = True
    choices.contribute = False
    choices.contribution_since = None
    choices.updated_at = START
    assert experiment_report(pilot, NOW)["baseline-v1"] == ZERO


@pytest.mark.parametrize(
    "changes",
    [
        {"app_environment": "production"},
        {"sandbox_enabled": True},
        {"member_recommendations_enabled": False},
        {"recommendation_collection_enabled": False},
    ],
)
def test_report_requires_enabled_local_collection(
    changes: dict[str, object], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        recommendation_collection_enabled=True,
    ).model_copy(update=changes)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "SessionLocal", lambda: pytest.fail("Unexpected database access"))
    assert cli.main(["report"]) == 1
    capture = capsys.readouterr()
    assert not capture.out and "requires local" in capture.err


def test_purge_commits_batches_and_still_runs_after_shutdown(
    pilot: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(
        member_recommendations_enabled=False, recommendation_collection_enabled=False
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    cutoff = NOW - timedelta(days=30)
    current = _display(cutoff + TICK)
    pilot.add(current)
    pilot.add_all(_display(cutoff) for _ in range(1001))
    pilot.flush()
    commits: list[int] = []

    def record_batch(session: Session, now: datetime) -> int:
        removed = purge_expired_exposures(session, now)
        if removed:
            event.listen(session, "after_commit", lambda _: commits.append(removed))
        return removed

    monkeypatch.setattr(cli, "purge_expired_exposures", record_batch)
    assert cli.main(["purge"]) == 0
    assert json.loads(capsys.readouterr().out) == {"purged": 1001}
    assert commits == [1000, 1]
    assert pilot.scalars(select(RecommendationExposure.id)).all() == [current.id]
    assert cli.main(["purge"]) == 0
    assert json.loads(capsys.readouterr().out) == {"purged": 0}


def test_report_error_does_not_print_private_data(
    pilot: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(
        session: Session, now: datetime, *, active_strategy: MemberRecommendationStrategy
    ) -> None:
        raise SQLAlchemyError(str(ALICE))

    monkeypatch.setattr(cli, "experiment_report", fail)
    assert cli.main(["report"]) == 1
    capture = capsys.readouterr()
    assert not capture.out and str(ALICE) not in capture.err
