from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.models import (
    RECIPE_PUBLICATION_STATE_MODERATION_HIDDEN,
    PreferenceEvent,
    Recipe,
    RecipeEdition,
    RecipeInstructionAction,
    RecipeRating,
    RecipeSave,
    RecipeVersion,
    RecipeVersionCategory,
    RecipeVersionPublication,
    RecommendationDismissal,
    User,
)
from app.repositories import content_recommendations as content
from app.repositories import recommendations
from app.seeds.identifiers import seed_uuid
from app.services.content_scoring import ContentPolicy
from app.services.recommendation_scoring import BaselineNormalization


def _id(key: str) -> UUID:
    return seed_uuid("recipe-lab-demo-v1", "recipe-version", key)


CAKE = _id("carrot-walnut-snack-cake-v1")
PECAN = _id("lower-sugar-pecan-carrot-cake-v2")
PASTA = _id("tomato-basil-spaghetti-v1")
RICE = _id("brown-rice-chickpea-bowl-v2")
SALAD = _id("tuna-white-bean-salad-v1")
POLICY = ContentPolicy(neutral_unsaves=True)


@pytest.fixture
def cook(seeded_api_engine: Engine) -> Iterator[tuple[Session, UUID]]:
    with Session(seeded_api_engine) as session:
        actor = uuid4()
        session.add(User(id=actor, display_name="Test cook", email=f"{actor}@test.invalid"))
        session.flush()
        yield session, actor


def _hide(session: Session, version_id: UUID) -> None:
    publication = session.get(RecipeVersionPublication, version_id)
    assert publication is not None
    publication.state = RECIPE_PUBLICATION_STATE_MODERATION_HIDDEN
    publication.state_changed_at += timedelta(seconds=1)
    publication.moderation_hidden_at = publication.state_changed_at
    publication.state_changed_by_user_id = publication.actor_user_id
    session.flush()


def test_signed_history_and_retrieval_use_separate_evidence(
    cook: tuple[Session, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    session, actor = cook
    other = uuid4()
    session.add(User(id=other, display_name="Other cook", email=f"{other}@test.invalid"))
    session.flush()
    session.add_all(
        [
            RecipeSave(user_id=actor, recipe_version_id=PASTA),
            RecipeRating(user_id=actor, recipe_version_id=CAKE, rating=1),
            PreferenceEvent(user_id=actor, recipe_version_id=CAKE, event_type="view"),
            PreferenceEvent(user_id=actor, recipe_version_id=CAKE, event_type="view"),
            PreferenceEvent(
                user_id=actor, recipe_version_id=RICE, event_type="save", saved_value=False
            ),
            PreferenceEvent(
                user_id=actor, recipe_version_id=SALAD, event_type="rating", rating_value=5
            ),
            PreferenceEvent(
                user_id=actor, recipe_version_id=SALAD, event_type="rating", rating_value=None
            ),
            RecipeSave(user_id=other, recipe_version_id=PECAN),
        ]
    )
    session.flush()
    # The database still excludes a touched edition when its rating was cleared.
    monkeypatch.setattr(recommendations, "MAX_RECOMMENDATION_CANDIDATES", 10)
    monkeypatch.setattr(content, "MAX_RECOMMENDATIONS", 4)
    shortlist = recommendations.load_recommendation_shortlist
    seen: list[UUID] = []

    def capture(
        session: Session, user_id: UUID, positive_source_ids: tuple[UUID, ...], history_size: int
    ) -> tuple[tuple[UUID, ...], BaselineNormalization]:
        seen.extend(positive_source_ids)
        return shortlist(session, user_id, positive_source_ids, history_size)

    monkeypatch.setattr(recommendations, "load_recommendation_shortlist", capture)
    data = content.load_content_data(session, actor, POLICY)
    rows = {item.recipe.recipe_version_id: item for item in data.history}
    assert set(rows) == {CAKE, PASTA, RICE}
    assert rows[CAKE].rating == 1 and rows[CAKE].viewed
    assert rows[RICE].saved is False
    assert rows[PASTA].saved is True
    assert seen == [PASTA]
    assert len(data.candidates) == 7
    assert {row.recipe_version_id for row in data.candidates}.isdisjoint({CAKE, PASTA, RICE, SALAD})
    assert data.staple_ingredient_ids
    assert content.load_content_data(session, actor, POLICY) == data


def test_history_priority_ties_and_exclusions_apply_before_truncation(
    cook: tuple[Session, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    session, actor = cook
    start = datetime(2026, 6, 1, tzinfo=UTC)
    session.add_all(
        [
            RecipeRating(user_id=actor, recipe_version_id=CAKE, rating=2, created_at=start),
            RecipeSave(user_id=actor, recipe_version_id=PECAN, created_at=start),
            PreferenceEvent(
                user_id=actor,
                recipe_version_id=PASTA,
                event_type="save",
                saved_value=False,
                occurred_at=start + timedelta(days=1),
            ),
            PreferenceEvent(
                user_id=actor,
                recipe_version_id=RICE,
                event_type="view",
                occurred_at=start + timedelta(days=2),
            ),
        ]
    )
    session.flush()
    monkeypatch.setattr(recommendations, "MAX_RECOMMENDATION_PROFILE_RECORDS", 3)
    data = content.load_content_data(session, actor, POLICY)
    assert [row.recipe.recipe_version_id for row in data.history] == [*sorted([CAKE, PECAN]), PASTA]
    assert RICE not in {row.recipe_version_id for row in data.candidates}
    monkeypatch.setattr(recommendations, "MAX_RECOMMENDATION_CANDIDATES", 51)
    assert len(content.load_content_data(session, actor, POLICY).history) == 1


def test_fork_credits_only_both_readable_exact_endpoints(cook: tuple[Session, UUID]) -> None:
    session, actor = cook
    session.add(
        PreferenceEvent(
            user_id=actor,
            recipe_version_id=CAKE,
            event_type="fork",
            related_recipe_version_id=PECAN,
            request_fingerprint="1" * 64,
        )
    )
    session.flush()
    data = content.load_content_data(session, actor, POLICY)
    rows = {signal.recipe.recipe_version_id: signal for signal in data.history}
    assert set(rows) == {CAKE, PECAN}
    assert rows[CAKE].adaptations == rows[PECAN].adaptations == 1
    assert rows[PECAN].recipe.base_recipe_version_id == CAKE
    assert rows[CAKE].recipe.recipe_id != rows[PECAN].recipe.recipe_id
    assert rows[CAKE].recipe.lineage_id == rows[PECAN].recipe.lineage_id
    assert not set(rows).intersection(row.recipe_version_id for row in data.candidates)
    _hide(session, PECAN)
    assert not content.load_content_data(session, actor, POLICY).history


def test_feature_rows_carry_governed_structure_and_measures(cook: tuple[Session, UUID]) -> None:
    session, actor = cook
    data = content.load_content_data(session, actor, POLICY)
    assert not data.history
    version = session.get(RecipeVersion, PASTA)
    assert version is not None
    row = next(candidate for candidate in data.candidates if candidate.recipe_version_id == PASTA)
    assert row.servings == version.servings
    assert row.ingredient_measures == tuple(
        recommendations.recommendation_ingredient_measure(item) for item in version.ingredients
    )
    assert row.category_ids == set(
        session.scalars(
            select(RecipeVersionCategory.recipe_category_id).where(
                RecipeVersionCategory.recipe_version_id == PASTA
            )
        )
    )
    assert row.action_type_ids == set(
        session.scalars(
            select(RecipeInstructionAction.action_type_id).where(
                RecipeInstructionAction.recipe_version_id == PASTA
            )
        )
    )
    assert row.action_type_ids and row.category_ids


def test_hidden_current_never_promotes_readable_predecessor(cook: tuple[Session, UUID]) -> None:
    session, actor = cook
    original = session.get(RecipeEdition, CAKE)
    assert original is not None
    stable = session.get(Recipe, original.recipe_id)
    assert stable is not None
    revised = RecipeVersion(
        lineage_id=original.lineage_id,
        created_by_user_id=original.attributed_author_user_id,
        version_number=4,
        title="A correction",
        servings=4,
    )
    session.add(revised)
    session.flush()
    session.add(
        RecipeVersionPublication(
            recipe_version_id=revised.id,
            actor_user_id=original.attributed_author_user_id,
        )
    )
    session.flush()
    session.add(
        RecipeEdition(
            recipe_version_id=revised.id,
            recipe_id=stable.id,
            lineage_id=original.lineage_id,
            attributed_author_user_id=original.attributed_author_user_id,
            edition_number=2,
            relation_kind="revision",
            previous_recipe_version_id=CAKE,
            declared_change_reason="correction",
        )
    )
    stable.current_recipe_version_id = revised.id
    session.add(RecipeRating(user_id=actor, recipe_version_id=CAKE, rating=2))
    session.flush()
    data = content.load_content_data(session, actor, POLICY)
    assert [(s.recipe.recipe_version_id, s.rating) for s in data.history] == [(CAKE, 2)]
    assert [c.recipe_version_id for c in data.candidates if c.recipe_id == stable.id] == [
        revised.id
    ]
    current = next(c for c in data.candidates if c.recipe_id == stable.id)
    assert current.base_recipe_version_id == CAKE
    dismissal = RecommendationDismissal(user_id=actor, recipe_id=stable.id, recipe_version_id=CAKE)
    session.add(dismissal)
    session.flush()
    assert stable.id not in {
        c.recipe_id for c in content.load_content_data(session, actor, POLICY).candidates
    }
    session.delete(dismissal)
    _hide(session, revised.id)
    # A fresh reader has no historical exclusions that might mask the regression.
    data = content.load_content_data(session, uuid4(), POLICY)
    assert stable.id not in {c.recipe_id for c in data.candidates}
    assert PECAN in {c.recipe_version_id for c in data.candidates}
