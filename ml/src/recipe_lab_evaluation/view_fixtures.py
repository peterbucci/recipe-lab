"""Fixed fictional browsing histories for the content-v2 follow-up, independent of July."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from .content_fixtures import _measure
from .dataset import (
    ELIGIBILITY_POLICY_VERSION,
    V4_SNAPSHOT_SCHEMA_VERSION,
    EvaluationSnapshot,
    EventType,
    SnapshotEligibility,
    SnapshotEvent,
    SnapshotRecipe,
    SnapshotStructuralFingerprint,
    create_snapshot,
)

_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/peterbucci/recipe-lab/issues/346/fixtures-v1")
# Each theme has a corrected edition, three adaptations and three independent dishes.
# The last independent dish is withheld. It must never appear in the candidate pool.
_THEMES = (
    (
        "Rice Bowl",
        "rice ginger sesame",
        "bowl",
        "steam",
        "salmon tofu egg",
        ("Ginger Chicken", "Sesame Noodles", "Cucumber Rice"),
    ),
    (
        "Lentil Soup",
        "lentil carrot cumin",
        "soup",
        "simmer",
        "tomato coconut ginger",
        ("Chickpea Curry", "Carrot Soup", "Lentil Stew"),
    ),
    (
        "Basil Pasta",
        "pasta garlic basil",
        "main",
        "boil",
        "tomato lemon spinach",
        ("Garlic Gnocchi", "Basil Ravioli", "Mushroom Pasta"),
    ),
    (
        "Oat Porridge",
        "oats milk cinnamon",
        "breakfast",
        "simmer",
        "apple pear banana",
        ("Cinnamon Toast", "Blueberry Oats", "Apple Oats"),
    ),
    (
        "Bean Tacos",
        "beans chili tortilla",
        "main",
        "grill",
        "corn avocado mango",
        ("Bean Burrito", "Chili Corn", "Grilled Avocado"),
    ),
    (
        "Potato Wedges",
        "potato garlic oil",
        "side",
        "roast",
        "dill lemon cumin",
        ("Garlic Carrots", "Potato Chips", "Ginger Carrots"),
    ),
    (
        "Fruit Muffins",
        "flour egg butter",
        "dessert",
        "bake",
        "apple banana blueberry",
        ("Butter Cake", "Lemon Cookies", "Pear Crumble"),
    ),
    (
        "Cucumber Salad",
        "cucumber mint lemon",
        "side",
        "toss",
        "chickpea tomato avocado",
        ("Mint Peas", "Lemon Slaw", "Bean Salad"),
    ),
)


def _catalog(cutoff: datetime) -> tuple[tuple[SnapshotRecipe, ...], ...]:
    themes = []
    for title, ingredients, category, method, flavors, others in _THEMES:
        family = uuid5(_NAMESPACE, f"{cutoff.date()}/{title}")
        original = uuid5(family, "recipe")
        rows: list[SnapshotRecipe] = []
        names = (title, title, *(f"{f.title()} {title}" for f in flavors.split()), *others)
        for i, name in enumerate(names):
            revision, adaptation = i == 1, 2 <= i <= 4
            main, *rest = ingredients.split() if i < 5 else name.lower().split()
            if adaptation:
                rest.append(flavors.split()[i - 2])
            servings = 2 if i % 2 else 4
            grams = servings * (65, 80, 90, 80, 100, 75, 85, 120)[i]
            published = cutoff - timedelta(days=45 if not i else 30 - i)
            digest = sha256(f"{name}/{grams}/{servings}/{method}".encode()).hexdigest()
            rows.append(
                SnapshotRecipe(
                    id=uuid5(family, f"version/{i}"),
                    title=name,
                    recipe_id=original if i < 2 else uuid5(family, f"recipe/{i}"),
                    lineage_id=family if i < 5 else uuid5(family, f"lineage/{i}"),
                    edition_number=2 if revision else 1,
                    version_number=i + 1 if i < 5 else 1,
                    relation_kind="revision"
                    if revision
                    else "adaptation"
                    if adaptation
                    else "original",
                    declared_change_reason="correction" if revision else None,
                    base_recipe_version_id=rows[0].id
                    if revision
                    else rows[1].id
                    if adaptation
                    else None,
                    created_at=published,
                    published_at=published,
                    ingredient_measures=(_measure(main, grams), *map(_measure, rest)),
                    servings=Decimal(servings),
                    category_ids=(uuid5(_NAMESPACE, f"category/{category}"),),
                    action_type_ids=(uuid5(_NAMESPACE, f"method/{method}"),),
                    structural_fingerprints=(
                        SnapshotStructuralFingerprint("synthetic-v1", digest),
                    ),
                )
            )
        themes.append(tuple(rows))
    return tuple(themes)


def _snapshot(month: int) -> EvaluationSnapshot:
    cutoff = datetime(2026, month, 1, tzinfo=UTC)
    cohort = uuid5(_NAMESPACE, cutoff.isoformat())
    themes = _catalog(cutoff)
    events: list[SnapshotEvent] = []

    def log(
        user: UUID, dish: SnapshotRecipe, day: int, kind: EventType, rating: int | None = None
    ) -> None:
        events.append(
            SnapshotEvent(
                id=uuid5(user, f"{kind}/{dish.id}/{day}"),
                user_id=user,
                recipe_version_id=dish.id,
                occurred_at=cutoff + timedelta(days=day),
                event_type=kind,
                saved_value=True if kind == "save" else None,
                rating_value=rating,
                related_recipe_version_id=None,
            )
        )

    for group in ("new", "views", "positive", "conflicting"):
        for i in range(20):
            user = uuid5(cohort, f"{group}/{i}")
            topic = user.int % len(themes)
            primary = themes[topic]
            other = themes[(topic + 1 + (user.int >> 8) % (len(themes) - 1)) % len(themes)]

            def preference(recipe: SnapshotRecipe, identity: UUID = user) -> UUID:
                return uuid5(identity, str(recipe.id))

            # Reserve labels before generating any history. Every fifth cook tries
            # a new theme. Some others choose two dishes within their usual theme.
            favorite, second, *related = sorted(primary[1:7], key=preference)
            discovery, *different = sorted(other[1:7], key=preference)
            if group == "views" and i == 19:
                # A heavy browser has only four siblings left. A family cap alone
                # can prevent a full list, independent of the scoring policy.
                for theme in themes:
                    for dish in theme[1:7]:
                        if dish.lineage_id != primary[1].lineage_id:
                            log(user, dish, -3, "view")
                log(user, primary[1], 1, "save")
                continue
            if group == "views":
                for j in range(1 + i % 4):
                    # Occasional curiosity is unrelated to the eventual save.
                    dish = different[j] if (i + j) % 3 == 0 else related[j]
                    log(user, dish, -8 + j, "view")
            if group in ("positive", "conflicting"):
                log(
                    user,
                    primary[0] if i % 6 == 0 else related[0],
                    -35 if i % 6 == 0 else -9,
                    "save",
                )
                if i % 3:
                    log(user, related[1], -6, "rating", 4 + i % 2)
                if i % 2:
                    log(user, different[0], -5, "view")
            if group == "conflicting":
                disliked = related[2] if i % 3 else different[1]
                if i % 2:
                    log(user, disliked, -4, "view")
                log(user, disliked, -2, "rating", 1 + i % 2)
            log(user, discovery if i % 5 == 0 else favorite, 1, "save")
            if i % 5 == 2:
                log(user, second, 3, "rating", 5)

    return create_snapshot(
        schema_version=V4_SNAPSHOT_SCHEMA_VERSION,
        dataset_id=f"synthetic-view-study-{cutoff.date()}-v1",
        cutoff=cutoff,
        limitations=(
            "Disjoint fictional cohorts reuse eight themes and cannot show member benefit.",
            "Scripted interests, incidental views and later choices do not use model scores.",
        ),
        recipes=tuple(row for theme in themes for row in theme[:-1]),
        eligibility_policy_version=ELIGIBILITY_POLICY_VERSION,
        eligibility=tuple(
            SnapshotEligibility(row.id, row.recipe_id, row.lineage_id, row != theme[-1])
            for theme in themes
            for row in theme[1:]
            if row.recipe_id is not None and row.lineage_id is not None
        ),
        events=tuple(events),
    )


def validation_snapshots() -> tuple[EvaluationSnapshot, ...]:
    return _snapshot(8), _snapshot(10)


def holdout_snapshot() -> EvaluationSnapshot:
    """Construct the final cohort only after validating and freezing the policy."""
    return _snapshot(12)
