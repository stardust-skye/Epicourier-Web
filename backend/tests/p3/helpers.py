"""Small builders shared by the Project 3 tests. No I/O, no model, no network."""

from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from api.recipe_catalogue import (
    CanonicalData,
    CanonicalRecipe,
    IngredientCatalogue,
    RecipeRequirement,
)

AS_OF = date(2026, 11, 10)


def day(offset: int) -> str:
    """ISO date ``offset`` days from AS_OF."""

    return (AS_OF + timedelta(days=offset)).isoformat()


def lot(
    ingredient_id: int,
    quantity: float = 1,
    expires: Optional[str] = None,
    name: str = "",
    unit: Optional[str] = None,
    lot_id: Optional[str] = None,
) -> Dict:
    return {
        "ingredient_id": ingredient_id,
        "name": name or f"ing-{ingredient_id}",
        "quantity": quantity,
        "unit": unit,
        "expiration_date": expires,
        "lot_id": lot_id,
    }


CATALOGUE_ROWS: List[Tuple[int, str]] = [
    (1, "Eggs"),
    (2, "Butter"),
    (3, "Milk"),
    (4, "Plain Flour"),
    (5, "Salt"),
    (6, "Olive Oil"),
    (7, "olive  oil"),  # alias of 6 (case + whitespace only)
    (8, "Chicken Breasts"),
    (9, "Marzipan"),
    (10, "Salted Butter"),
]


def catalogue(rows: Iterable[Tuple[int, str]] = CATALOGUE_ROWS) -> IngredientCatalogue:
    return IngredientCatalogue.from_rows(rows, version="test-catalogue")


def recipe(
    recipe_id: int,
    name: str,
    ingredient_ids: Sequence[int],
    cat: Optional[IngredientCatalogue] = None,
    required: Optional[Dict[int, float]] = None,
) -> CanonicalRecipe:
    cat = cat or catalogue()
    required = required or {}
    return CanonicalRecipe(
        recipe_id=recipe_id,
        name=name,
        requirements=tuple(
            RecipeRequirement(
                ingredient_id=i,
                name=cat.name_of(i) or f"ingredient #{i}",
                required_quantity=required.get(i),
            )
            for i in sorted(ingredient_ids)
        ),
    )


def canonical(
    *recipes: CanonicalRecipe, cat: Optional[IngredientCatalogue] = None
) -> CanonicalData:
    cat = cat or catalogue()
    return CanonicalData(catalogue=cat, recipes={r.recipe_id: r for r in recipes})
