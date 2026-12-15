from collections.abc import Iterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.api.routes import recommendations
from app.core.config import Settings, get_settings
from app.models import RECIPE_PUBLICATION_STATE_MODERATION_HIDDEN, RecipeVersionPublication
from app.repositories.recipes import (
    RecipeCardEngagementAggregate,
    get_recipe_card_engagement_aggregates,
)
from app.schemas.recipes import RecipeCardSummary
from app.seeds import load_bundled_catalog, seed_catalog
from app.testing.recommendation_fixtures import seed_recommendation_examples
from tests.application import application_with_database
from tests.conftest import isolated_postgres_engine, make_alembic_config
from tests.member_session import authenticate_client, create_member_credentials
from tests.recommendation_support import set_recommendation_choices, settings_headers

PATH = "/api/my/recommendations"
FEATURED = {
    "version": 1,
    "strategy": "baseline-v1",
    "mode": "featured",
    "items": [],
    "receipt": None,
}


@pytest.fixture(scope="module")
def member_catalog(postgres_url: str) -> Iterator[tuple[Engine, UUID, UUID]]:
    with isolated_postgres_engine(postgres_url) as engine:
        config = make_alembic_config()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with Session(engine) as session, session.begin():
            seed_catalog(session, load_bundled_catalog())
            chicken, pasta = seed_recommendation_examples(session)
        with Session(engine) as session, session.begin():
            assert seed_recommendation_examples(session) == (chicken, pasta)
        yield engine, chicken, pasta


def test_member_cards_require_an_onboarded_session_and_an_enabled_local_experiment(
    member_catalog: tuple[Engine, UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, _, _ = member_catalog
    unfinished = create_member_credentials(engine, user_id=uuid4(), handle=None)
    member = create_member_credentials(engine, user_id=uuid4(), handle="shelf_member")
    monkeypatch.delenv("MEMBER_RECOMMENDATIONS_ENABLED", raising=False)
    monkeypatch.delenv("RECOMMENDATION_COLLECTION_ENABLED", raising=False)
    settings = Settings(app_environment="local")

    def unexpected_ranking(*args: object, **kwargs: object) -> None:
        pytest.fail("Disabled and unauthorized requests must not load history.")

    monkeypatch.setattr(recommendations, "member_shelf", unexpected_ranking)
    with application_with_database(engine) as app, TestClient(app) as client:
        app.dependency_overrides[get_settings] = lambda: settings
        assert client.get(PATH).status_code == 401
        authenticate_client(client, unfinished)
        assert client.get(PATH).status_code == 403
        authenticate_client(client, member)
        response = client.get(PATH)
        assert response.json() == {**FEATURED, "mode": "disabled"}
        assert response.headers["cache-control"] == "private, no-store"
        assert "Cookie" in response.headers["vary"]
        settings.member_recommendations_enabled = True
        assert settings.research.member_recommendations_enabled
        assert not settings.research.recommendation_collection_enabled
        settings.recommendation_collection_enabled = True
        assert settings.research.recommendation_collection_enabled
        settings.app_environment = "production"
        assert not settings.research.recommendation_collection_enabled
        assert client.get(f"{PATH}/settings").status_code == 403
        assert client.get(PATH).json() == {**FEATURED, "mode": "disabled"}
        settings.app_environment = "local"
        settings.sandbox_enabled = True
        assert not settings.research.member_recommendations_enabled
        assert not settings.research.recommendation_collection_enabled


def test_member_cards_use_only_the_current_session_and_public_card_fields(
    member_catalog: tuple[Engine, UUID, UUID],
) -> None:
    engine, chicken, pasta = member_catalog
    alice = create_member_credentials(engine, user_id=uuid4(), handle="shelf_alice")
    bob = create_member_credentials(engine, user_id=uuid4(), handle="shelf_bob")
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        recommendation_collection_enabled=False,
    )
    with application_with_database(engine) as app, TestClient(app) as client:
        app.dependency_overrides[get_settings] = lambda: settings
        authenticate_client(client, alice)
        set_recommendation_choices(client)
        assert client.get(PATH).json() == FEATURED
        for limit in (0, 5):
            assert client.get(PATH, params={"limit": limit}).status_code == 422
        client.put(
            f"/api/recipes/{chicken}/save", headers={"Idempotency-Key": str(uuid4())}
        ).raise_for_status()
        response = client.get(PATH)
        assert response.headers["cache-control"] == "private, no-store"
        assert "Cookie" in response.headers["vary"]
        body = response.json()
        assert set(body) == set(FEATURED)
        assert body["version"] == 1 and body["strategy"] == "baseline-v1"
        assert body["mode"] == "for_you"
        assert isinstance(body["receipt"], str) and body["receipt"]
        assert 1 <= len(body["items"]) <= 4
        assert str(alice.user_id) not in response.text
        assert str(chicken) not in response.text
        for item in body["items"]:
            assert set(item) == {"recipe", "reason_code"}
            assert item["reason_code"] == "similar_saved"
            assert set(item["recipe"]) == set(RecipeCardSummary.model_fields)
            assert item["recipe"]["is_current"]
        assert len({i["recipe"]["recipe_id"] for i in body["items"]}) == len(body["items"])
        top = body["items"][0]["recipe"]
        assert top["id"] == str(pasta)
        assert top["title"] == "Garlic Chicken Pasta"
        exact = client.get(f"/api/recipes/{pasta}").json()
        assert exact["recipe_id"] == top["recipe_id"]
        assert client.get(PATH, params={"limit": 1}).json()["items"] == body["items"][:1]
        authenticate_client(client, bob)
        set_recommendation_choices(client)
        assert client.get(PATH, params={"user_id": str(alice.user_id)}).json() == FEATURED
        client.cookies.clear()
        assert client.get(PATH).status_code == 401


def test_content_strategy_is_operator_selected_only_in_the_local_pilot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MEMBER_RECOMMENDATION_STRATEGY", raising=False)
    default = Settings(app_environment="local", member_recommendations_enabled=True)
    assert default.research.member_recommendation_strategy == "baseline-v1"
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        member_recommendation_strategy="content-v2",
    )
    assert settings.research.member_recommendation_strategy == "content-v2"
    for change in (
        {"sandbox_enabled": True},
        {"app_environment": "production"},
        {"member_recommendations_enabled": False},
    ):
        disabled = settings.model_copy(update=change)
        assert disabled.research.member_recommendation_strategy == "baseline-v1"


def test_content_shelf_is_private_grounded_and_receipt_bound(
    member_catalog: tuple[Engine, UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import member_recommendations

    engine, chicken, _ = member_catalog
    alice = create_member_credentials(engine, user_id=uuid4(), handle="content_alice")
    bob = create_member_credentials(engine, user_id=uuid4(), handle="content_bob")
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        member_recommendation_strategy="content-v2",
        recommendation_collection_enabled=False,
    )
    with application_with_database(engine) as app, TestClient(app) as client:
        app.dependency_overrides[get_settings] = lambda: settings
        authenticate_client(client, alice)
        assert client.get(PATH).json()["mode"] == "disabled"
        set_recommendation_choices(client)
        assert client.get(PATH).json() == {**FEATURED, "strategy": "content-v2"}
        client.put(
            f"/api/recipes/{chicken}/save", headers={"Idempotency-Key": str(uuid4())}
        ).raise_for_status()
        response = client.get(PATH, params={"strategy": "baseline-v1"})
        assert response.headers["cache-control"] == "private, no-store"
        body = response.raise_for_status().json()
        assert body["strategy"] == "content-v2" and body["mode"] == "for_you"
        assert 1 <= len(body["items"]) <= 4
        assert len({i["recipe"]["recipe_id"] for i in body["items"]}) == len(body["items"])
        for item in body["items"]:
            assert set(item) == {"recipe", "reason_code"}
            assert item["recipe"]["is_current"] and item["recipe"]["id"] != str(chicken)
            assert item["reason_code"] in {"similar_saved", "similar_method", "similar_category"}
        assert str(alice.user_id) not in response.text
        first = body["items"][0]["recipe"]
        feedback = {"receipt": body["receipt"], "position": 0, "recipe_version_id": first["id"]}
        assert client.post(f"{PATH}/dismissals", json=feedback).status_code == 204
        assert first["recipe_id"] not in {
            i["recipe"]["recipe_id"] for i in client.get(PATH).json()["items"]
        }
        client.delete(
            f"{PATH}/dismissals/{first['recipe_id']}", headers=settings_headers(client)
        ).raise_for_status()
        assert client.get("/api/recommendations").json()["strategy"] == "baseline-v1"
        authenticate_client(client, bob)
        set_recommendation_choices(client)
        assert not client.get(PATH).json()["items"]
        authenticate_client(client, alice)

        def invalid_features(*args: object, **kwargs: object) -> None:
            raise ValueError("invalid scoring features")

        monkeypatch.setattr(member_recommendations, "score_content", invalid_features)
        fallback = client.get(PATH).raise_for_status().json()
        assert fallback["strategy"] == "baseline-v1"
        assert fallback["receipt"] and fallback["items"]
        feedback = {
            "receipt": fallback["receipt"],
            "position": 0,
            "recipe_version_id": fallback["items"][0]["recipe"]["id"],
        }
        assert client.post(f"{PATH}/dismissals", json=feedback).status_code == 204


@pytest.mark.parametrize("strategy", ["baseline-v1", "content-v2"])
def test_card_withdrawn_during_hydration_is_dropped_without_replacement(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    with isolated_postgres_engine(postgres_url) as engine:
        config = make_alembic_config()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with Session(engine) as session, session.begin():
            chicken, pasta = seed_recommendation_examples(session)
        member = create_member_credentials(engine, user_id=uuid4(), handle="shelf_reader")
        settings = Settings(
            app_environment="local",
            member_recommendations_enabled=True,
            recommendation_collection_enabled=True,
        )
        if strategy == "content-v2":
            settings.member_recommendation_strategy = "content-v2"

        def withdraw(
            session: Session, ids: list[UUID]
        ) -> dict[UUID, RecipeCardEngagementAggregate]:
            engagement = get_recipe_card_engagement_aggregates(session, ids)
            assert ids == [pasta]
            with Session(engine) as writer, writer.begin():
                publication = writer.get(RecipeVersionPublication, pasta)
                assert publication is not None
                publication.state = RECIPE_PUBLICATION_STATE_MODERATION_HIDDEN
                publication.state_changed_at += timedelta(seconds=1)
                publication.moderation_hidden_at = publication.state_changed_at
                publication.state_changed_by_user_id = publication.actor_user_id
            return engagement

        with application_with_database(engine) as app, TestClient(app) as client:
            app.dependency_overrides[get_settings] = lambda: settings
            authenticate_client(client, member)
            set_recommendation_choices(client, track_displays=True)
            client.put(
                f"/api/recipes/{chicken}/save", headers={"Idempotency-Key": str(uuid4())}
            ).raise_for_status()
            ranked = client.get(PATH).json()
            assert ranked["items"][0]["recipe"]["id"] == str(pasta)
            monkeypatch.setattr(recommendations, "get_recipe_card_engagement_aggregates", withdraw)
            assert client.get(PATH).json() == {**FEATURED, "strategy": strategy}
            assert client.get(f"/api/recipes/{pasta}").status_code == 404
            display = {"receipt": ranked["receipt"], "position": 0, "recipe_version_id": str(pasta)}
            assert client.post(f"{PATH}/displays", json=display).status_code == 409
            assert client.post(f"{PATH}/dismissals", json=display).status_code == 409
