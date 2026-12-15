"""Three fictional cooks and a simulated background cohort for the static comparison."""

from dataclasses import dataclass, replace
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
    validate_snapshot,
)
from .simulator import CohortSimulationConfig, simulate_preference_cohort

SEED = 331
STEPS = 8
BACKGROUND_COOKS = 96
_CUTOFF = datetime(2026, 9, 1, tzinfo=UTC)
_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/peterbucci/recipe-lab/issues/331/fixture-v1")


@dataclass(frozen=True, slots=True)
class ExampleCook:
    key: Literal["mira", "theo", "june"]
    name: str
    user_id: UUID


EXAMPLES = (
    ExampleCook("mira", "Mira", uuid5(_NAMESPACE, "cook/mira")),
    ExampleCook("theo", "Theo", uuid5(_NAMESPACE, "cook/theo")),
    ExampleCook("june", "June", uuid5(_NAMESPACE, "cook/june")),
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
    "Miso Mushroom Ramen": "noodles mushroom miso egg scallion sesame",
    "Teriyaki Salmon Rice": "salmon rice soy ginger scallion",
    "Spicy Peanut Noodles": "noodles peanut chili garlic lime",
    "Crispy Sesame Tofu": "tofu sesame garlic soy chili",
    "Scallion Egg Pancakes": "egg scallion flour sesame",
    "Cucumber Rice Rolls": "cucumber rice nori sesame avocado",
    "Chicken Dumplings": "chicken ginger garlic scallion flour",
    "Thai Basil Chicken": "chicken basil chili garlic rice",
    "Mushroom Risotto": "rice mushroom parmesan garlic onion",
    "Spinach Ricotta Ravioli": "pasta spinach ricotta parmesan garlic",
    "Roasted Tomato Soup": "tomato onion garlic basil carrot",
    "Margherita Pizza": "flour tomato mozzarella basil",
    "Garlic Parmesan Potatoes": "potato garlic parmesan butter",
    "Lemon Herb Chicken": "lemon chicken garlic rosemary butter",
    "Pesto Gnocchi": "potato flour basil garlic parmesan walnut",
    "Caprese Salad": "tomato mozzarella basil olive-oil",
    "Blueberry Yogurt Parfait": "blueberry yogurt oats honey",
    "Banana Walnut Bread": "banana walnut egg flour butter cinnamon",
    "Cinnamon French Toast": "bread milk egg cinnamon butter",
    "Apple Crumble": "apple oats cinnamon flour butter",
    "Chocolate Oat Cookies": "chocolate oats egg flour butter",
    "Strawberry Chia Pudding": "strawberry chia milk honey",
    "Peach Overnight Oats": "peach oats yogurt milk honey",
    "Lemon Poppy Muffins": "lemon poppy egg flour milk butter",
    "Black Bean Burrito": "beans tortilla rice cumin avocado",
    "Roasted Corn Salad": "corn tomato lime chili avocado",
    "Sweet Potato Chili": "sweet-potato beans tomato chili cumin",
    "Avocado Lime Toast": "avocado bread lime chili",
    "Spiced Lentil Dal": "lentil garlic ginger cumin tomato",
    "Chickpea Falafel": "chickpea garlic cumin parsley onion",
    "Coconut Vegetable Curry": "coconut ginger carrot chickpea chili",
    "Mango Black Bean Tacos": "mango beans lime tortilla chili",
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
        dataset_id="synthetic-comparison-catalog-v2",
        cutoff=_CUTOFF,
        limitations=("Fictional catalog for comparing ranking behavior only.",),
        recipes=tuple(recipes),
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
        eligibility=tuple(eligibility),
        events=(),
    )


def comparison_snapshot() -> EvaluationSnapshot:
    """Give the three illustrated profiles their own evaluations on the shared catalog."""

    background = simulate_preference_cohort(
        _catalog(),
        CohortSimulationConfig(
            seed=SEED, profile_count=BACKGROUND_COOKS, training_items_per_profile=9
        ),
    )
    versions = {recipe.title: recipe.id for recipe in background.recipes}
    mira, theo, june = EXAMPLES

    def action(
        cook: ExampleCook, title: str, minute: int, *, rating: int | None = None
    ) -> SnapshotEvent:
        return SnapshotEvent(
            id=uuid5(_NAMESPACE, f"event/{cook.key}/{title}"),
            user_id=cook.user_id,
            recipe_version_id=versions[title],
            occurred_at=_CUTOFF + timedelta(minutes=minute),
            event_type="rating" if rating is not None else "save",
            saved_value=True if rating is None else None,
            rating_value=rating,
            related_recipe_version_id=None,
        )

    examples = (
        # Keep the background fixed. Each cook starts after its last training event.
        action(mira, "Apple Cinnamon Oats", -8),
        action(mira, "Blueberry Yogurt Parfait", -7),
        action(mira, "Peach Overnight Oats", -6),
        action(mira, "Berry Oat Pancakes", -5, rating=5),
        action(mira, "Banana Oat Muffins", -4),
        action(mira, "Cinnamon French Toast", -3),
        action(mira, "Apple Crumble", -2),
        action(mira, "Lemon Blueberry Cake", -1),
        action(mira, "Lemon Poppy Muffins", 1),
        action(theo, "Basil Pesto Toast", -8),
        action(theo, "Tomato Bruschetta", -7),
        action(theo, "Tomato Basil Pasta", -6),
        action(theo, "Margherita Pizza", -5),
        action(theo, "Caprese Salad", -4, rating=5),
        action(theo, "Avocado Lime Toast", -3),
        action(theo, "Roasted Corn Salad", -2),
        action(theo, "Mango Black Bean Tacos", -1),
        action(theo, "Crispy Bean Tacos", 1),
        action(june, "Ginger Salmon Bowl", -8),
        action(june, "Sesame Tofu Bowl", -7),
        action(june, "Chili Garlic Noodles", -6, rating=5),
        action(june, "Chickpea Curry", -5),
        action(june, "Apple Cinnamon Oats", -4),
        action(june, "Ginger Fried Rice", -3),
        action(june, "Miso Mushroom Ramen", -2),
        action(june, "Spicy Peanut Noodles", -1),
        action(june, "Crispy Sesame Tofu", 1),
    )
    return create_snapshot(
        schema_version=background.schema_version,
        dataset_id="synthetic-comparison-v2",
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


def replay_snapshot(
    snapshot: EvaluationSnapshot, cook: ExampleCook, step: int
) -> EvaluationSnapshot:
    """Isolate one cook and reveal only a prefix of their history to the rankers."""
    if not 0 <= step <= STEPS:
        raise ValueError("Step is outside the comparison timeline.")
    scripted = {profile.user_id for profile in EXAMPLES}
    background = [event for event in snapshot.events if event.user_id not in scripted]
    personal = sorted(
        (event for event in snapshot.events if event.user_id == cook.user_id),
        key=lambda event: event.occurred_at,
    )
    training = [event for event in personal if event.occurred_at < snapshot.cutoff]
    holdout = [event for event in personal if event.occurred_at >= snapshot.cutoff]
    if len(training) != STEPS or len(holdout) != 1:
        raise ValueError("Each comparison needs a full timeline and one final save.")
    return validate_snapshot(replace(snapshot, events=(*background, *training[:step], *holdout)))
