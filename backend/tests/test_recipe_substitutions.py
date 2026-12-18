from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models import RecipeVersionPublication
from app.repositories.recipe_diffs import get_recipe_versions_for_diff
from app.services import recipe_substitutions
from tests.application import application_with_database, application_with_session
from tests.database import session_with_outer_rollback

# Pin the public URLs and the actual occurrence IDs independently of seed key generation.
CAKE = UUID("29454eba-3a4e-5380-b48c-c49dc3697b17")
PECAN_CAKE = UUID("1494c532-7bec-5208-8bf7-e5f48057697b")
OATS = UUID("19d12077-5a1e-5b4a-b303-492a30fa6137")
OAT_MILK = UUID("24319c8e-676d-51e7-8c82-c1f552163d4e")
RISOTTO = UUID("cc8b05a8-c271-59a6-af60-83dc1b655ffe")


@pytest.fixture
def client(seeded_api_engine: Engine) -> Iterator[TestClient]:
    with (
        application_with_database(seeded_api_engine) as application,
        TestClient(application) as api,
    ):
        yield api


@pytest.mark.parametrize(
    ("source", "target", "rows", "facts"),
    [
        (
            CAKE,
            PECAN_CAKE,
            ["cfa1076c-e4f3-51a1-97bd-2d8729c160c8", "37fa6360-8aad-57a4-bc7b-c4bb09badfdb"],
            [
                "8 servings",
                "white sugar from 180 g to 140 g",
                "100 g of walnuts",
                "100 g of pecans",
            ],
        ),
        (
            OATS,
            OAT_MILK,
            ["7adcc732-411e-5fc2-b86a-b247535028a3"],
            ["2 servings", "240 ml of oat milk", "240 ml of milk", "120 g of Greek yogurt"],
        ),
    ],
)
def test_comparisons_link_anonymous_readers_to_the_exact_published_pair(
    client: TestClient, source: UUID, target: UUID, rows: list[str], facts: list[str]
) -> None:
    response = client.get(f"/api/recipes/{source}/substitutions")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert not response.cookies
    body = response.json()
    assert body["recipe_version_id"] == str(source)
    assert [item["recipe_ingredient_id"] for item in body["options"]] == rows
    for item in body["options"]:
        assert set(item) == {
            "recipe_ingredient_id",
            "kind",
            "title",
            "description",
            "target_version_id",
        }
        assert item["kind"] == "comparison"
        assert item["target_version_id"] == str(target)
        assert all(fact in item["description"] for fact in facts)

    comparison = client.get(f"/api/recipes/{target}/diff")
    assert comparison.status_code == 200
    assert comparison.json()["base_version"]["id"] == str(source)


def test_risotto_references_both_melting_steps_without_a_conversion(client: TestClient) -> None:
    response = client.get(f"/api/recipes/{RISOTTO}/substitutions")
    assert response.status_code == 200
    (option,) = response.json()["options"]
    assert option["recipe_ingredient_id"] == "5057f69a-ad51-5bbb-ac08-65aea73a4805"
    assert option["kind"] == "guidance"
    assert option["target_version_id"] is None
    assert "Step 1 melts" in option["description"] and "Step 2 melts" in option["description"]
    assert "40 g" not in option["description"]


def test_unknown_examples_are_never_inferred_from_an_ingredient_or_reverse_edge(
    client: TestClient,
) -> None:
    for version in (PECAN_CAKE, OAT_MILK):
        response = client.get(f"/api/recipes/{version}/substitutions")
        assert response.status_code == 200
        assert response.json() == {"recipe_version_id": str(version), "options": []}
    assert client.get("/api/recipes/invalid/substitutions").status_code == 422
    assert client.get(f"/api/recipes/{uuid4()}/substitutions").status_code == 404
    assert client.post(f"/api/recipes/{CAKE}/substitutions").status_code == 405


@pytest.mark.parametrize("state", ["author_withdrawn", "moderation_hidden"])
@pytest.mark.parametrize("hidden", [CAKE, PECAN_CAKE])
def test_unavailable_source_is_not_found_and_unavailable_target_is_not_disclosed(
    seeded_api_engine: Engine, state: str, hidden: UUID
) -> None:
    with session_with_outer_rollback(seeded_api_engine) as session:
        publication = session.get(RecipeVersionPublication, hidden)
        assert publication is not None
        publication.state_changed_at += timedelta(seconds=1)
        publication.state = state
        if state == "author_withdrawn":
            publication.author_withdrawn_at = publication.state_changed_at
        else:
            publication.moderation_hidden_at = publication.state_changed_at
        session.flush()
        with application_with_session(session) as application, TestClient(application) as api:
            response = api.get(f"/api/recipes/{CAKE}/substitutions")
            if hidden == CAKE:
                assert response.status_code == 404
                assert response.json()["error"]["code"] == "recipe_not_found"
            else:
                assert response.status_code == 200
                assert response.json() == {"recipe_version_id": str(CAKE), "options": []}


@pytest.mark.parametrize(
    "mismatch", ["parent", "lineage", "servings", "amount", "unit", "occurrence", "action"]
)
def test_snapshot_drift_suppresses_the_whole_comparison(
    seeded_api_engine: Engine, monkeypatch: pytest.MonkeyPatch, mismatch: str
) -> None:
    # Use detached snapshots so the database's immutability guarantees stay in force.
    with Session(seeded_api_engine) as session:
        snapshots = get_recipe_versions_for_diff(session, {CAKE, PECAN_CAKE})
        session.expunge_all()
        cake, pecan = snapshots[CAKE], snapshots[PECAN_CAKE]
        if mismatch == "parent":
            pecan.parent_version_id = uuid4()
        elif mismatch == "lineage":
            pecan.lineage_id = uuid4()
        elif mismatch == "servings":
            cake.servings = Decimal(4)
        elif mismatch == "amount":
            pecan.ingredients[2].quantity_min = Decimal(180)
        elif mismatch == "unit":
            cake.ingredients[2].measurement_unit_id = uuid4()
        elif mismatch == "occurrence":
            pecan.ingredients[5].id = uuid4()
        else:
            cake.instructions[2].actions[0].inputs[0].recipe_ingredient_id = uuid4()
        monkeypatch.setattr(
            recipe_substitutions, "get_recipe_versions_for_diff", lambda *_: snapshots
        )
        assert recipe_substitutions.public_substitution_options(session, CAKE) == []
