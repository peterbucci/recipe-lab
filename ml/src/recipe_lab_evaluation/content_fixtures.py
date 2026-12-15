"""Three independent scripted cohorts for testing content ranking at a fixed cutoff."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from .dataset import (
    ELIGIBILITY_POLICY_VERSION,
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    EventType,
    SnapshotEligibility,
    SnapshotEvent,
    SnapshotIngredientMeasure,
    SnapshotRecipe,
    SnapshotStructuralFingerprint,
    create_snapshot,
)

_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/peterbucci/recipe-lab/issues/270/fixtures-v1")


def _measure(name: str, amount: int | None = None, unit: str = "gram") -> SnapshotIngredientMeasure:
    return SnapshotIngredientMeasure(
        ingredient_id=uuid5(_NAMESPACE, f"ingredient/{name}"),
        kind="exact" if amount is not None else "qualitative",
        quantity_min=Decimal(amount) if amount is not None else None,
        quantity_max=None,
        measurement_unit_id=uuid5(_NAMESPACE, f"unit/{unit}") if amount is not None else None,
        package_size_id=None,
        qualitative_value=None if amount is not None else "unspecified",
    )


def _snapshot(month: int, cohort: int) -> EvaluationSnapshot:
    cutoff = datetime(2026, month, 1, tzinfo=UTC)
    namespace = uuid5(_NAMESPACE, cutoff.isoformat())
    recipes: dict[str, SnapshotRecipe] = {}
    events: list[SnapshotEvent] = []

    def identity(kind: str, name: str) -> UUID:
        return uuid5(namespace, f"{kind}/{name}")

    def dish(
        key: str,
        title: str,
        ingredients: str,
        amount: int,
        servings: int | None,
        category: str,
        method: str,
        *,
        unit: str = "gram",
        parent: str | None = None,
        version: int = 1,
        revision: bool = False,
        day: int = -35,
    ) -> None:
        source = recipes[parent] if parent else None
        main, *others = ingredients.split()
        published = cutoff + timedelta(days=day)
        digest = sha256(
            f"{ingredients}/{amount}/{unit}/{servings}/{category}/{method}".encode()
        ).hexdigest()
        recipes[key] = SnapshotRecipe(
            id=identity("version", key),
            title=title,
            recipe_id=source.recipe_id if source and revision else identity("recipe", key),
            lineage_id=source.lineage_id if source else identity("lineage", key),
            version_number=version,
            edition_number=2 if revision else 1,
            relation_kind="revision" if revision else "adaptation" if source else "original",
            declared_change_reason="correction" if revision else None,
            base_recipe_version_id=source.id if source else None,
            created_at=published,
            published_at=published,
            ingredient_measures=(_measure(main, amount, unit), *map(_measure, others)),
            servings=Decimal(servings) if servings else None,
            category_ids=(uuid5(_NAMESPACE, f"category/{category}"),),
            action_type_ids=(uuid5(_NAMESPACE, f"method/{method}"),),
            structural_fingerprints=(SnapshotStructuralFingerprint("synthetic-v1", digest),),
        )

    # One prior edition, its correction, and four independent adaptations of that correction.
    dish("old", "Lemon Potatoes", "potato lemon oil", 240, 2, "side", "roast")
    dish(
        "lemon",
        "Lemon Potatoes",
        "potato lemon oil",
        360,
        2,
        "side",
        "roast",
        parent="old",
        version=2,
        revision=True,
        day=-18,
    )
    for version, spice in enumerate(("dill", "cumin", "chili", "mint"), start=3):
        dish(
            spice,
            f"{spice.title()} Lemon Potatoes",
            f"potato lemon oil {spice}",
            720,
            4,
            "side",
            "roast",
            parent="lemon",
            version=version,
            day=version - 17,
        )

    # Identical features except for the cooking action, in two independent lineages.
    for method in ("fry", "roast"):
        dish(method, "Golden Potatoes", "potato oil garlic", 360, 2, "side", method)
    dish("chips", "Crisp Potato Chips", "potato oil", 180, 1, "snack", "fry")
    dish("mash", "Potato Mash", "potato butter", 540, 3, "side", "mash")
    dish("pea", "Pea Soup", "pea mint stock", 400, 4, "soup", "simmer")
    dish(
        "lime",
        "Lime Pea Soup",
        "pea lime stock",
        200,
        2,
        "soup",
        "simmer",
        parent="pea",
        version=2,
        day=-19,
    )
    dish("thick", "Thick Pea Soup", "pea mint stock", 500, 2, "soup", "simmer")
    dish("carrot", "Carrot Soup", "carrot cumin stock", 300, 2, "soup", "simmer")
    dish("roots", "Golden Carrots", "carrot oil garlic", 360, 2, "side", "roast")
    dish("rice", "Ginger Rice", "rice ginger", 150, 2, "bowl", "steam")
    dish("sesame", "Sesame Rice", "rice sesame ginger", 300, 4, "bowl", "steam")
    dish("porridge", "Ginger Rice Porridge", "rice ginger", 90, 3, "bowl", "simmer")
    dish("cup", "Lime Rice", "rice lime", 1, 2, "bowl", "steam", unit="cup")
    dish("wok", "Egg Fried Rice", "rice egg ginger oil", 200, None, "bowl", "fry")
    dish("pear", "Ginger Pears", "pear ginger", 360, 2, "dessert", "poach")
    dish("cake", "Lemon Cake", "flour lemon egg", 250, 8, "dessert", "bake")

    def action(
        cook: str,
        key: str,
        day: int,
        kind: EventType,
        *,
        saved: bool | None = None,
        rating: int | None = None,
        child: str | None = None,
    ) -> None:
        events.append(
            SnapshotEvent(
                id=identity("event", f"{cook}/{key}/{day}/{kind}"),
                user_id=identity("cook", cook),
                recipe_version_id=recipes[key].id,
                event_type=kind,
                occurred_at=cutoff + timedelta(days=day),
                saved_value=saved,
                rating_value=rating,
                related_recipe_version_id=recipes[child].id if child else None,
            )
        )

    # Training histories. The earlier edition remains useful as an exact source only.
    action("revision", "old", -22, "rating", rating=(5, 4, 5)[cohort])
    action("method", ("roots", "chips", "roots")[cohort], -7, "save", saved=True)
    action("portion", ("rice", "sesame", "rice")[cohort], -5, "rating", rating=5)
    action("browser", ("wok", "lemon", "thick")[cohort], -3, "view")
    action("adapter", "lemon", -14, "fork", child="dill")
    action("soup", "pea", -8, "save", saved=True)
    action("soup", "thick", -6, "rating", rating=1)
    action("soup", ("cake", "pear", "chips")[cohort], -4, "view")
    action("changed", "sesame", -10, "save", saved=True)
    action("changed", "sesame", -1, "save", saved=False)
    action("changed", "cup", -6, "rating", rating=4)
    action("changed", ("roots", "mash", "pear")[cohort], -5, "view")
    action("contrast", "roast", -9, "rating", rating=5)
    action("contrast", "fry", -8, "rating", rating=2)
    action("contrast", "chips", -7, "view")
    action("explorer", "mash", -5, "save", saved=True)
    action("explorer", "pear", -4, "save", saved=True)
    action("explorer", "carrot", -3, "rating", rating=4)
    action("explorer", "wok", -2, "rating", rating=1)

    # Two cooks have exhausted most of the catalog. Both still have more than four
    # choices, but only one can fill four slots under a two-per-family maximum.
    for cook, remaining in (("one", ("lemon",)), ("two", ("lemon", "pea"))):
        untouched = {recipes[name].lineage_id for name in remaining}
        for key, recipe in recipes.items():
            if recipe.lineage_id not in untouched:
                action(cook, key, -3, "view")

    # Fixed outcomes authored independently of the models. Each column is a different
    # cohort, with some novelty, repeats within a family and counterexamples.
    outcomes = {
        "cold-a": ("rice", "cake", "cumin"),
        "cold-b": ("pear", "roast", "carrot"),
        "revision": ("lemon", "lemon", "lemon"),
        "method": ("roast", "fry", "fry"),
        "portion": ("sesame", "rice", "porridge"),
        "browser": ("rice", "dill", "cake"),
        "adapter": ("mint", "cumin", "chili"),
        "soup": ("lime", "carrot", "lime"),
        "changed": ("rice", "wok", "rice"),
        "contrast": ("roots", "lemon", "roots"),
        "explorer": ("cake", "sesame", "lime"),
        "one": ("dill", "chili", "mint"),
        "two": ("pea", "lime", "cumin"),
    }
    for cook, choices in outcomes.items():
        action(cook, choices[cohort], 0, "save", saved=True)
    action("adapter", ("chili", "mint", "cumin")[cohort], 1, "rating", rating=4)
    action("two", ("cumin", "dill", "pea")[cohort], 2, "rating", rating=5)

    return create_snapshot(
        schema_version=V4_SNAPSHOT_SCHEMA_VERSION,
        dataset_id=f"synthetic-content-{cutoff.date()}-v1",
        cutoff=cutoff,
        limitations=(
            "Scripted outcomes from fictional cooks cannot establish real member benefit.",
            "Independent cohorts reuse catalog designs to expose controlled feature contrasts.",
        ),
        recipes=tuple(recipes.values()),
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
        eligibility=tuple(
            SnapshotEligibility(recipe.id, recipe.recipe_id, recipe.lineage_id, True)
            for key, recipe in recipes.items()
            if key != "old" and recipe.recipe_id is not None and recipe.lineage_id is not None
        ),
        events=tuple(events),
    )


def validation_snapshots() -> tuple[EvaluationSnapshot, ...]:
    """Two fixed validation windows with separate users and labels."""

    return _snapshot(3, 0), _snapshot(5, 1)


def holdout_snapshot() -> EvaluationSnapshot:
    """Final July cohort, evaluated only after the policy has been frozen."""

    return _snapshot(7, 2)
