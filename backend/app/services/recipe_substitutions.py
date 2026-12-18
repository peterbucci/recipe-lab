"""Read-only comparisons of specific published examples, never conversion rules."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import RecipeVersion
from app.repositories.recipe_diffs import (
    get_recipe_version_diff_identity,
    get_recipe_versions_for_diff,
)
from app.schemas.recipes import RecipeSubstitutionOption
from app.seeds.identifiers import action_uuid, measurement_uuid, seed_uuid

_DATASET = "recipe-lab-demo-v1"


@dataclass(frozen=True)
class _Occurrence:
    key: str
    ingredient: str
    name: str
    amount: int
    unit: str
    uses: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class _Example:
    key: str
    title: str
    servings: int
    occurrences: tuple[_Occurrence, ...]

    @property
    def id(self) -> UUID:
        return seed_uuid(_DATASET, "recipe-version", self.key)

    def row_id(self, key: str) -> UUID:
        return seed_uuid(_DATASET, "recipe-ingredient", f"{self.key}:{key}")

    def matches(self, version: RecipeVersion) -> bool:
        if (
            version.id != self.id
            or version.title != self.title
            or version.servings != self.servings
        ):
            return False
        rows = {row.id: row for row in version.ingredients}
        for expected in self.occurrences:
            row = rows.get(self.row_id(expected.key))
            if (
                row is None
                or row.ingredient_id != seed_uuid(_DATASET, "ingredient", expected.ingredient)
                or row.name != expected.name
                or row.measure_mode != "exact"
                or row.quantity_min != expected.amount
                or row.measurement_unit_id != measurement_uuid("unit", expected.unit)
                or row.unit_display != expected.unit
            ):
                return False
            # Follow the exact occurrence through the published action inputs.
            actual = [
                (step.display_order + 1, action.action_type_id)
                for step in version.instructions
                for action in step.actions
                for item in action.inputs
                if item.recipe_ingredient_id == row.id
            ]
            if actual != [(n, action_uuid("action-type", kind)) for n, kind in expected.uses]:
                return False
        return True


_BAKE = ((4, "spread"), (4, "bake"), (4, "cool"))
_SUGAR = ((3, "whisk"), *_BAKE)
_NUTS = ((3, "fold"), *_BAKE)
_CHILL = ((1, "stir"), (2, "cover"), (2, "refrigerate"), (3, "stir"))
_YOGURT = _Occurrence("yogurt", "greek-yogurt", "Greek yogurt", 120, "g", _CHILL)

_CAKE = _Example(
    "carrot-walnut-snack-cake-v1",
    "Carrot Walnut Snack Cake",
    8,
    (
        _Occurrence("sugar", "granulated-sugar", "White sugar", 180, "g", _SUGAR),
        _Occurrence("nuts", "walnut", "Walnut", 100, "g", _NUTS),
    ),
)
_PECAN_CAKE = _Example(
    "lower-sugar-pecan-carrot-cake-v2",
    "Lower-Sugar Pecan Carrot Cake",
    8,
    (
        _Occurrence("sugar", "granulated-sugar", "White sugar", 140, "g", _SUGAR),
        _Occurrence("nuts", "pecan", "Pecan", 100, "g", _NUTS),
    ),
)
_OATS = _Example(
    "apple-cinnamon-overnight-oats-v1",
    "Apple Cinnamon Overnight Oats",
    2,
    (_Occurrence("milk", "milk", "Milk", 240, "ml", _CHILL), _YOGURT),
)
_OAT_MILK = _Example(
    "oat-milk-apple-overnight-oats-v2",
    "Oat-Milk Apple Overnight Oats",
    2,
    (_Occurrence("oat-milk", "oat-milk", "Oat milk", 240, "ml", _CHILL), _YOGURT),
)
_RISOTTO = _Example(
    "mushroom-pea-risotto-v1",
    "Mushroom Pea Risotto",
    4,
    (_Occurrence("butter", "butter", "Butter", 40, "g", ((1, "melt"), (2, "melt"), (4, "serve"))),),
)
_EXAMPLES = {
    _CAKE.id: (_CAKE, _PECAN_CAKE),
    _OATS.id: (_OATS, _OAT_MILK),
    _RISOTTO.id: (_RISOTTO, None),
}


def public_substitution_options(
    session: Session, recipe_version_id: UUID
) -> list[RecipeSubstitutionOption] | None:
    """Distinguish an unreadable source (None) from no available examples ([])."""
    example = _EXAMPLES.get(recipe_version_id)
    if example is None:
        return [] if get_recipe_version_diff_identity(session, recipe_version_id) else None

    source, alternative = example
    ids = {source.id}
    if alternative is not None:
        ids.add(alternative.id)
    versions = get_recipe_versions_for_diff(session, ids)
    base = versions.get(source.id)
    if base is None:
        return None
    if not source.matches(base):
        return []
    if alternative is None:
        return [
            RecipeSubstitutionOption(
                recipe_ingredient_id=source.row_id("butter"),
                kind="guidance",
                title="Check both steps that melt butter",
                description=(
                    "Step 1 melts butter for the mushrooms. Step 2 melts the rest for the onion "
                    "and rice. Review both steps by hand. There’s no reviewed replacement amount."
                ),
                target_version_id=None,
            )
        ]

    target = versions.get(alternative.id)
    if (
        target is None
        or target.parent_version_id != base.id
        or target.lineage_id != base.lineage_id
        or not alternative.matches(target)
    ):
        return []
    if source == _CAKE:
        return [
            RecipeSubstitutionOption(
                recipe_ingredient_id=source.row_id(key),
                kind="comparison",
                title=title,
                description=(
                    "For 8 servings, the adaptation reduces white sugar from 180 g to 140 g "
                    "and swaps 100 g of walnuts for 100 g of pecans."
                ),
                target_version_id=target.id,
            )
            for key, title in (("sugar", "Less white sugar"), ("nuts", "Pecans instead of walnuts"))
        ]
    return [
        RecipeSubstitutionOption(
            recipe_ingredient_id=source.row_id("milk"),
            kind="comparison",
            title="Oat milk in overnight oats",
            description=(
                "For 2 servings, this version uses 240 ml of oat milk in place of 240 ml of "
                "milk. It keeps 120 g of Greek yogurt and changes the wording of the steps. "
                "These amounts describe this recipe only."
            ),
            target_version_id=target.id,
        )
    ]
