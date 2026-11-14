"""
recipe_catalogue.py — canonical recipe and ingredient data (Project 3, M3).

The inventory recommender treats Gemini output as an untrusted proposal. To check
a proposal we need data the model did not write: which recipes exist, what each
one requires, and which ingredient names the application actually knows. This
module provides that, loaded from the checked-in Supabase export under
``backend/dataset`` so it works offline, in CI, and without credentials.

Identity rules (deliberately strict — no similarity matching):

* An ingredient's identity is its catalogue ``id``.
* The catalogue contains rows whose names differ only by case/whitespace
  (e.g. several "Olive Oil" / "olive oil" rows). Those rows form an *alias
  group*: they are the same food recorded twice. Alias groups are exact after
  normalisation (casefold + collapsed whitespace); "Egg" and "Eggs" are NOT
  aliases.
* A free-text name resolves to an id only through exact normalised equality.
  A near miss stays unresolved; it is never upgraded to a verified identity.
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

DATASET_DIR = Path(__file__).resolve().parents[1] / "dataset"
INGREDIENTS_CSV = "ingredients-supabase.csv"
RECIPES_CSV = "recipes-supabase.csv"
RECIPE_INGREDIENT_MAP_CSV = "recipe_ingredient_map-supabase.csv"

# Pinned so drift in the export is visible in tests and in every response.
EXPECTED_INGREDIENT_COUNT = 448

_WS = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """Casefold and collapse whitespace. The only normalisation applied."""

    return _WS.sub(" ", str(name)).strip().casefold()


@dataclass(frozen=True)
class RecipeRequirement:
    """One canonical ingredient a recipe needs.

    ``required_quantity`` is ``None`` when the source data has no quantity that
    is comparable with inventory units; the requirement is then satisfied by any
    positive usable quantity.
    """

    ingredient_id: int
    name: str
    required_quantity: Optional[float] = None
    unit: Optional[str] = None


@dataclass(frozen=True)
class CanonicalRecipe:
    recipe_id: int
    name: str
    requirements: Tuple[RecipeRequirement, ...]

    @property
    def ingredient_ids(self) -> FrozenSet[int]:
        return frozenset(r.ingredient_id for r in self.requirements)


@dataclass(frozen=True)
class IngredientCatalogue:
    """The application's ingredient list: id -> canonical name."""

    names: Mapping[int, str]
    version: str
    _by_norm: Mapping[str, FrozenSet[int]] = field(repr=False, compare=False)

    @classmethod
    def from_rows(cls, rows: Iterable[Tuple[int, str]], version: str):
        names: Dict[int, str] = {}
        by_norm: Dict[str, set] = {}
        for ingredient_id, name in rows:
            iid = int(ingredient_id)
            if iid in names:
                raise ValueError(f"duplicate ingredient id {iid} in catalogue")
            names[iid] = str(name)
            by_norm.setdefault(normalize_name(name), set()).add(iid)
        return cls(
            names=names,
            version=version,
            _by_norm={k: frozenset(v) for k, v in by_norm.items()},
        )

    def __len__(self) -> int:
        return len(self.names)

    def __contains__(self, ingredient_id: object) -> bool:
        try:
            return int(ingredient_id) in self.names  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False

    def name_of(self, ingredient_id: int) -> Optional[str]:
        return self.names.get(int(ingredient_id))

    def ids_for_name(self, name: str) -> FrozenSet[int]:
        """Every catalogue id whose name equals ``name`` after normalisation."""

        return self._by_norm.get(normalize_name(name), frozenset())

    def alias_group(self, ingredient_id: int) -> FrozenSet[int]:
        """The id plus every catalogue id with the identical normalised name."""

        name = self.names.get(int(ingredient_id))
        if name is None:
            return frozenset({int(ingredient_id)})
        return self._by_norm[normalize_name(name)]

    def all_names(self) -> List[str]:
        return list(self.names.values())


@dataclass(frozen=True)
class CanonicalData:
    """Catalogue plus recipes, with a version string for provenance."""

    catalogue: IngredientCatalogue
    recipes: Mapping[int, CanonicalRecipe]

    @property
    def version(self) -> str:
        return self.catalogue.version


def _sha256_of(paths: Iterable[Path]) -> str:
    h = hashlib.sha256()
    for path in paths:
        h.update(path.name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def load_canonical_data(dataset_dir: Path = DATASET_DIR) -> CanonicalData:
    """Read the dataset export. Pure function of the files on disk."""

    dataset_dir = Path(dataset_dir)
    ing_path = dataset_dir / INGREDIENTS_CSV
    rec_path = dataset_dir / RECIPES_CSV
    map_path = dataset_dir / RECIPE_INGREDIENT_MAP_CSV

    version = "dataset-sha256:" + _sha256_of([ing_path, rec_path, map_path])[:16]

    with ing_path.open(encoding="utf-8", newline="") as fh:
        catalogue = IngredientCatalogue.from_rows(
            ((int(row["id"]), row["name"]) for row in csv.DictReader(fh)),
            version=version,
        )

    with rec_path.open(encoding="utf-8", newline="") as fh:
        recipe_names = {int(row["id"]): row["name"] for row in csv.DictReader(fh)}

    requirements: Dict[int, List[RecipeRequirement]] = {}
    with map_path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rid = int(row["recipe_id"])
            iid = int(row["ingredient_id"])
            name = catalogue.name_of(iid)
            if name is None:
                # A map row pointing outside the catalogue cannot be verified;
                # keep it so the recipe is not silently made easier, but name it
                # by id. Evidence for it will be marked unverified.
                name = f"ingredient #{iid}"
            # `relative_unit_100` is expressed in the catalogue's nutrition unit
            # ("100 g", "1 tbsp"), which is not comparable with inventory units.
            # Requirements are therefore presence-based in production.
            requirements.setdefault(rid, []).append(
                RecipeRequirement(ingredient_id=iid, name=name)
            )

    recipes = {
        rid: CanonicalRecipe(
            recipe_id=rid,
            name=recipe_names[rid],
            requirements=tuple(sorted(reqs, key=lambda r: r.ingredient_id)),
        )
        for rid, reqs in requirements.items()
        if rid in recipe_names
    }
    return CanonicalData(catalogue=catalogue, recipes=recipes)


@lru_cache(maxsize=1)
def default_canonical_data() -> CanonicalData:
    """Process-wide cached copy of the dataset export."""

    return load_canonical_data(DATASET_DIR)
