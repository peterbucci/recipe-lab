"""Check the committed seed state in a read-only transaction before opening a demo."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import RecipeVersion, RecipeVersionPublication, RecipeVersionVisibilityEvent
from app.seeds import load_bundled_catalog, seed_catalog
from app.seeds.identifiers import seed_uuid


def verify_seed_state(session: Session) -> None:
    # Reuse the loader's content checks, including edition topology, publication
    # provenance and recomputed structural fingerprints. A missing row must fail
    # verification, even if the normal additive loader could recreate it.
    catalog = load_bundled_catalog()
    versions = {
        seed_uuid(catalog.metadata.dataset_id, "recipe-version", recipe.key)
        for recipe in catalog.recipes
    }
    if set(session.scalars(select(RecipeVersion.id))) != versions:
        raise ValueError("Incomplete demo seed state.")
    report = seed_catalog(session, catalog)
    if report.created_total or report.reused["recipe_versions"] != len(catalog.recipes):
        raise ValueError("Incomplete demo seed state.")

    # The seed report uses two historical aliases. Every other application table
    # defaults to empty, including new tables introduced by future migrations.
    expected = report.reused.copy()
    expected["recipe_version_ingredients"] = expected.pop("recipe_ingredients")
    expected["recipe_version_instructions"] = expected.pop("recipe_instructions")
    expected["sandbox_generations"] = 1
    # A publication trigger records the initial visibility transition separately.
    expected["recipe_version_visibility_events"] = len(versions)
    initial = select(RecipeVersionVisibilityEvent.recipe_version_id).where(
        RecipeVersionVisibilityEvent.previous_state.is_(None),
        RecipeVersionVisibilityEvent.state == "published",
    )
    published = select(RecipeVersionPublication.recipe_version_id).where(
        RecipeVersionPublication.state == "published"
    )
    if set(session.scalars(initial)) != versions or set(session.scalars(published)) != versions:
        raise ValueError("Unexpected seed visibility.")
    if set(expected).difference(Base.metadata.tables):
        raise ValueError("Unrecognized demo seed entity.")
    for name, table in Base.metadata.tables.items():
        if session.scalar(select(func.count()).select_from(table)) != expected[name]:
            raise ValueError("Unexpected data in a fresh demo generation.")
