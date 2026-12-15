"""Three fictional cooks and a simulated background cohort for the static comparison."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from .dataset import (
    ELIGIBILITY_POLICY_VERSION,
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    SnapshotEligibility,
    SnapshotEvent,
    SnapshotIngredientMeasure,
    SnapshotRecipe,
    SnapshotStructuralFingerprint,
    create_snapshot,
)
from .simulator import CohortSimulationConfig, simulate_preference_cohort

SEED = 331
_CUTOFF = datetime(2026, 9, 1, tzinfo=UTC)
_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/peterbucci/recipe-lab/issues/331/fixture-v1")


@dataclass(frozen=True, slots=True)
class ExampleCook:
    key: Literal["new", "one-save", "established"]
    name: str
    user_id: UUID


EXAMPLES = (
    ExampleCook("new", "Mira", uuid5(_NAMESPACE, "cook/new")),
    ExampleCook("one-save", "Theo", uuid5(_NAMESPACE, "cook/one-save")),
    ExampleCook("established", "June", uuid5(_NAMESPACE, "cook/established")),
)

# Each dish is an independent original with a single eligible edition.
_DISHES = {
    "Tomato Basil Pasta": "pasta tomato basil garlic parmesan",
    "Lemon Basil Pasta": "pasta lemon basil garlic parmesan",
    "Tomato Bruschetta": "bread tomato basil garlic",
    "Basil Pesto Toast": "bread basil garlic parmesan walnut",
    "Ginger Salmon Bowl": "salmon rice ginger sesame cucumber",
    "Sesame Tofu Bowl": "tofu rice sesame cucumber garlic",
    "Ginger Fried Rice": "rice egg ginger sesame scallion",
    "Chili Garlic Noodles": "noodles chili garlic sesame scallion",
    "Chickpea Curry": "chickpea tomato garlic ginger cumin",
    "Coconut Lentil Soup": "lentil coconut carrot ginger cumin",
    "Carrot Ginger Soup": "carrot ginger coconut onion",
    "Crispy Bean Tacos": "tortilla beans tomato chili cumin",
    "Berry Oat Pancakes": "blueberry oats egg milk flour",
    "Banana Oat Muffins": "banana oats egg flour cinnamon",
    "Lemon Blueberry Cake": "lemon blueberry egg flour butter",
    "Apple Cinnamon Oats": "apple oats milk cinnamon",
}
DISH_NUMBERS = {
    uuid5(_NAMESPACE, f"version/{title}"): number for number, title in enumerate(_DISHES, start=1)
}
_INGREDIENT_IDS = {
    name: uuid5(_NAMESPACE, f"ingredient/{name}")
    for ingredients in _DISHES.values()
    for name in ingredients.split()
}
INGREDIENT_NAMES = {key: name for name, key in _INGREDIENT_IDS.items()}


def _catalog() -> EvaluationSnapshot:
    published = _CUTOFF - timedelta(days=60)
    recipes = []
    eligibility = []
    for title, ingredients in _DISHES.items():
        version = uuid5(_NAMESPACE, f"version/{title}")
        recipe = uuid5(_NAMESPACE, f"recipe/{title}")
        family = uuid5(_NAMESPACE, f"family/{title}")
        measures = tuple(
            SnapshotIngredientMeasure(
                ingredient_id=_INGREDIENT_IDS[name],
                kind="qualitative",
                quantity_min=None,
                quantity_max=None,
                measurement_unit_id=None,
                package_size_id=None,
                qualitative_value="unspecified",
            )
            for name in ingredients.split()
        )
        digest = sha256(ingredients.encode()).hexdigest()
        recipes.append(
            SnapshotRecipe(
                id=version,
                recipe_id=recipe,
                lineage_id=family,
                title=title,
                created_at=published,
                published_at=published,
                version_number=1,
                edition_number=1,
                relation_kind="original",
                ingredient_measures=measures,
                structural_fingerprints=(SnapshotStructuralFingerprint("synthetic-v1", digest),),
            )
        )
        eligibility.append(SnapshotEligibility(version, recipe, family, True))
    return create_snapshot(
        schema_version=V4_SNAPSHOT_SCHEMA_VERSION,
        dataset_id="synthetic-comparison-catalog-v1",
        cutoff=_CUTOFF,
        limitations=("Fictional catalog for comparing ranking behavior only.",),
        recipes=tuple(recipes),
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
        eligibility=tuple(eligibility),
        events=(),
    )


def comparison_snapshot() -> EvaluationSnapshot:
    """Give the three illustrated profiles their own evaluations on the shared catalog."""

    background = simulate_preference_cohort(_catalog(), CohortSimulationConfig(seed=SEED))
    versions = {recipe.title: recipe.id for recipe in background.recipes}
    new, one_save, established = EXAMPLES

    def action(
        cook: ExampleCook, title: str, day: int, *, rating: int | None = None
    ) -> SnapshotEvent:
        return SnapshotEvent(
            id=uuid5(_NAMESPACE, f"event/{cook.key}/{title}"),
            user_id=cook.user_id,
            recipe_version_id=versions[title],
            occurred_at=_CUTOFF + timedelta(days=day),
            event_type="rating" if rating is not None else "save",
            saved_value=True if rating is None else None,
            rating_value=rating,
            related_recipe_version_id=None,
        )

    examples = (
        action(one_save, "Basil Pesto Toast", -1),
        action(established, "Ginger Salmon Bowl", -18),
        action(established, "Sesame Tofu Bowl", -11),
        action(established, "Chili Garlic Noodles", -8, rating=5),
        action(established, "Chickpea Curry", -4),
        action(established, "Apple Cinnamon Oats", -2),
        # These later saves make all three profiles evaluable without entering training.
        action(new, "Apple Cinnamon Oats", 1),
        action(one_save, "Tomato Bruschetta", 2),
        action(established, "Ginger Fried Rice", 3),
    )
    return create_snapshot(
        schema_version=background.schema_version,
        dataset_id="synthetic-comparison-v1",
        cutoff=background.cutoff,
        limitations=(
            *background.limitations,
            "Three fictional histories and outcomes are scripted outside the background simulator.",
        ),
        recipes=background.recipes,
        eligibility_policy_version=background.eligibility_policy_version,
        eligibility=background.eligibility,
        events=(*background.events, *examples),
    )
