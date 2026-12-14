"""Optional synthetic pair for the local recommendation walkthrough."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import settings
from app.seeds import load_bundled_catalog, seed_catalog
from app.seeds.identifiers import seed_uuid
from app.seeds.schema import (
    RecipeActionSeed,
    RecipeIngredientSeed,
    RecipeInstructionSeed,
    RecipeSeed,
    SeedCatalog,
)


def _action(verb: str, *inputs: str) -> RecipeActionSeed:
    return RecipeActionSeed(key=verb, action_type=verb, inputs=list(inputs))


def seed_recommendation_examples(session: Session) -> tuple[UUID, UUID]:
    """Add two independent recipes and return the save target and expected match, in order."""
    if settings.http.environment == "production" or settings.sandbox.enabled:
        raise RuntimeError("Recommendation examples require a local or test database.")

    catalog = load_bundled_catalog()
    names = {item.key: item.canonical_name for item in catalog.ingredients}

    def ingredient(
        key: str, quantity: int, unit: str, notes: str | None = None
    ) -> RecipeIngredientSeed:
        return RecipeIngredientSeed(
            key=key,
            ingredient=key,
            name=names[key],
            quantity=Decimal(quantity),
            unit=unit,
            preparation_notes=notes,
        )

    chicken = RecipeSeed(
        key="garlic-chicken-v1",
        version_number=1,
        title="Garlic Chicken",
        description="Sliced chicken tossed in garlic oil and fresh lemon juice.",
        servings=Decimal(2),
        categories=["dinner"],
        ingredients=[
            ingredient("chicken-breast", 250, "g", "freshly cooked and sliced"),
            ingredient("garlic", 3, "clove", "minced"),
            ingredient("olive-oil", 30, "ml"),
            ingredient("lemon-juice", 15, "ml"),
        ],
        instructions=[
            RecipeInstructionSeed(
                key="garlic-oil",
                text="Warm the garlic in the olive oil in a skillet until fragrant.",
                actions=[_action("warm", "garlic", "olive-oil")],
            ),
            RecipeInstructionSeed(
                key="chicken",
                text="Off the heat, toss the sliced chicken with the garlic oil and lemon juice.",
                actions=[_action("toss", "chicken-breast", "garlic", "olive-oil", "lemon-juice")],
            ),
        ],
    )
    pasta = RecipeSeed(
        key="garlic-chicken-pasta-v1",
        version_number=1,
        title="Garlic Chicken Pasta",
        description="Spaghetti coated in lemon and garlic oil with sliced chicken.",
        servings=chicken.servings,
        categories=chicken.categories,
        ingredients=[*chicken.ingredients, ingredient("spaghetti", 160, "g")],
        instructions=[
            RecipeInstructionSeed(
                key="pasta",
                text="Boil the spaghetti according to the package directions and drain.",
                actions=[_action("boil", "spaghetti"), _action("drain", "spaghetti")],
            ),
            *chicken.instructions,
            RecipeInstructionSeed(
                key="finish",
                text="Toss the spaghetti with the garlic chicken in the skillet and serve.",
                actions=[_action("toss", "spaghetti", *(item.key for item in chicken.ingredients))],
            ),
        ],
    )
    examples = SeedCatalog.model_validate(
        {**catalog.model_dump(exclude={"recipes"}), "recipes": [chicken, pasta]}
    )
    seed_catalog(session, examples)
    return (
        seed_uuid(catalog.metadata.dataset_id, "recipe-version", chicken.key),
        seed_uuid(catalog.metadata.dataset_id, "recipe-version", pasta.key),
    )
