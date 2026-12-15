"""Fixed, fictional cutoff cases shared by offline evaluation and walkthroughs."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import product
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

_CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/peterbucci/recipe-lab/issues/269/fixture-v1")


def _id(kind: str, key: str) -> UUID:
    return uuid5(_NAMESPACE, f"{kind}/{key}")


def _dish(
    key: str,
    title: str,
    ingredients: str,
    category: str,
    action: str,
    *,
    day: int = -28,
    correction_of: str | None = None,
    adaptation_of: str | None = None,
) -> SnapshotRecipe:
    # Every family here has one or two versions. Only a correction keeps the stable ID.
    parent = correction_of or adaptation_of
    published = _CUTOFF + timedelta(days=day)
    digest = sha256(f"{ingredients}/{category}/{action}".encode()).hexdigest()
    return SnapshotRecipe(
        id=_id("version", key),
        recipe_id=_id("recipe", correction_of or key),
        lineage_id=_id("lineage", parent or key),
        created_at=published,
        published_at=published,
        title=title,
        version_number=2 if parent else 1,
        edition_number=2 if correction_of else 1,
        base_recipe_version_id=_id("version", parent) if parent else None,
        relation_kind="revision"
        if correction_of
        else "adaptation"
        if adaptation_of
        else "original",
        declared_change_reason="correction" if correction_of else None,
        ingredient_measures=tuple(
            SnapshotIngredientMeasure(
                ingredient_id=_id("ingredient", ingredient),
                kind="qualitative",
                quantity_min=None,
                quantity_max=None,
                measurement_unit_id=None,
                package_size_id=None,
                qualitative_value="unspecified",
            )
            for ingredient in ingredients.split()
        ),
        category_ids=(_id("category", category),),
        action_type_ids=(_id("action", action),),
        structural_fingerprints=(SnapshotStructuralFingerprint("synthetic-v1", digest),),
    )


def _event(
    profile: str,
    key: str,
    day: int,
    kind: EventType,
    *,
    saved: bool | None = None,
    rating: int | None = None,
    child: str | None = None,
) -> SnapshotEvent:
    return SnapshotEvent(
        id=_id("event", f"{profile}/{key}/{day}/{kind}"),
        user_id=_id("profile", profile),
        recipe_version_id=_id("version", key),
        occurred_at=_CUTOFF + timedelta(days=day),
        event_type=kind,
        saved_value=saved,
        rating_value=rating,
        related_recipe_version_id=_id("version", child) if child else None,
    )


def _stress_bowls() -> tuple[SnapshotRecipe, ...]:
    # 2,048 ties. For the rice cook these match two ingredients just like the
    # unpopular Zesty Ginger Rice. They win retrieval on global score, but lose
    # on ingredient similarity when the full catalog is ranked.
    combinations = product(
        ("beef", "chicken", "cod", "egg", "pork", "salmon", "shrimp", "tofu"),
        ("broccoli", "cabbage", "carrot", "kale", "peas", "radish", "spinach", "zucchini"),
        ("basil", "cilantro", "dill", "mint", "oregano", "parsley", "rosemary", "thyme"),
        ("cashew", "almond", "peanut", "walnut"),
    )
    return tuple(
        _dish(
            f"bowl-{protein}-{veg}-{herb}-{nut}",
            f"Ginger rice with {protein}, {veg}, {herb} and {nut}",
            f"ginger rice {protein} {veg} {herb} {nut}",
            "bowl",
            "steam",
        )
        for protein, veg, herb, nut in combinations
    )


def eligibility_fixture(*, stress: bool = False) -> EvaluationSnapshot:
    """Keep the same four profiles, labels and edition history at both catalog sizes."""

    current: tuple[SnapshotRecipe, ...] = (
        _dish("rice", "Steamed Ginger Rice", "ginger rice", "side", "steam"),
        _dish("zesty", "Zesty Ginger Rice", "ginger rice", "side", "bake"),
        _dish("miso", "Miso Rice Porridge", "ginger rice miso", "bowl", "simmer"),
        _dish("fried", "Egg Fried Rice", "rice egg ginger", "bowl", "fry"),
        _dish("soba", "Sesame Soba", "sesame soba", "noodles", "boil"),
        _dish("cool", "Cucumber Soba", "sesame soba cucumber", "noodles", "chill"),
        _dish("greens", "Spinach Soba", "sesame spinach soba", "noodles", "boil"),
        _dish("spicy", "Ginger Soba", "ginger sesame soba", "noodles", "fry"),
        _dish("roll", "Sesame Cabbage Rolls", "cabbage rice sesame", "side", "steam"),
        _dish(
            "soup-2",
            "Lemon Chickpea Soup",
            "lemon chickpea carrot",
            "soup",
            "simmer",
            day=-4,
            correction_of="soup",
        ),
        _dish("tomato", "Tomato Chickpeas", "tomato chickpea", "side", "roast"),
        _dish(
            "pepper",
            "Pepper Chickpeas",
            "tomato chickpea pepper",
            "side",
            "roast",
            day=-7,
            adaptation_of="tomato",
        ),
        _dish("stew", "Tomato Squash Stew", "tomato squash ginger", "soup", "simmer"),
        _dish("pilaf", "Squash Pilaf", "squash barley chickpea", "bowl", "steam"),
        _dish("mash", "Squash Mash", "squash chickpea", "side", "mash"),
        _dish("roast", "Ginger Roast", "squash ginger potato", "side", "roast"),
        _dish("lentil", "Tomato Lentils", "tomato lentil", "soup", "simmer"),
        _dish("pear", "Ginger Poached Pears", "ginger pear", "dessert", "poach"),
        _dish("salad", "Carrot Salad", "sesame lemon carrot", "side", "toss"),
    )
    if stress:
        current += _stress_bowls()
    history = (
        _dish("soup", "Lemon Chickpea Soup", "lemon chickpea", "soup", "simmer"),
        _dish("hidden", "Early Lentil Soup", "lentil ginger", "soup", "simmer"),
        _dish("withdrawn", "Early Pumpkin Salad", "pumpkin sesame", "side", "toss"),
    )
    later = (
        _dish(
            "cool-2",
            "Cucumber Soba",
            "sesame soba cucumber vinegar",
            "noodles",
            "chill",
            day=1,
            correction_of="cool",
        ),
        _dish(
            "puree",
            "Squash Puree",
            "squash chickpea carrot",
            "side",
            "blend",
            day=3,
            adaptation_of="mash",
        ),
    )
    eligibility = tuple(
        SnapshotEligibility(dish.id, dish.recipe_id, dish.lineage_id, True)
        for dish in current
        if dish.recipe_id is not None and dish.lineage_id is not None
    ) + tuple(
        SnapshotEligibility(
            _id("version", f"{key}-current"), _id("recipe", key), _id("lineage", key), False
        )
        for key in ("hidden", "withdrawn", "erased", "unknown")
    )
    events = (
        # One training save. Another cook's low rating depresses the holdout dish.
        _event("rice", "rice", -9, "save", saved=True),
        _event("rice", "zesty", 0, "save", saved=True),
        _event("rice", "miso", 2, "rating", rating=4),
        _event("rice", "pear", 3, "view"),
        # The post-cutoff correction earns stable-recipe credit only.
        _event("soba", "soba", -11, "save", saved=True),
        _event("soba", "zesty", -8, "rating", rating=1),
        _event("soba", "spicy", -6, "save", saved=True),
        _event("soba", "spicy", -1, "save", saved=False),
        _event("soba", "cool-2", 2, "rating", rating=5),
        _event("soba", "greens", 3, "save", saved=True),
        # Readable history can supply evidence without becoming a candidate.
        _event("soup", "soup", -12, "save", saved=True),
        _event("soup", "hidden", -9, "view"),
        _event("soup", "tomato", -7, "fork", child="pepper"),
        _event("soup", "soup-2", 1, "save", saved=True),
        _event("soup", "stew", 2, "rating", rating=5),
        _event("soup", "stew", 4, "rating", rating=3),
        # A fork labels its source. An undone save contributes no positive.
        _event("squash", "pilaf", -2, "rating", rating=5),
        _event("squash", "roast", 1, "save", saved=True),
        _event("squash", "roast", 2, "save", saved=False),
        _event("squash", "mash", 3, "fork", child="puree"),
    )
    return create_snapshot(
        schema_version=V4_SNAPSHOT_SCHEMA_VERSION,
        dataset_id="synthetic-eligibility-stress-v1" if stress else "synthetic-eligibility-v1",
        cutoff=_CUTOFF,
        limitations=(
            "Fictional profiles and scripted outcomes provide no evidence of member benefit.",
            "Hidden and withdrawn current editions have readable predecessors only.",
            "Erased content and incomplete visibility history are excluded from scoring.",
        ),
        recipes=current + history + later,
        events=events,
        eligibility=eligibility,
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
    )
