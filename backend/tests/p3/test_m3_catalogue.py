"""
Project 3 M3 — canonical recipe/ingredient data (api/recipe_catalogue.py).

The catalogue count is pinned: if the dataset export changes, these tests fail
first and loudly, rather than verification silently drifting.
"""

import csv

import pytest

from api.recipe_catalogue import (
    DATASET_DIR,
    EXPECTED_INGREDIENT_COUNT,
    INGREDIENTS_CSV,
    IngredientCatalogue,
    default_canonical_data,
    load_canonical_data,
    normalize_name,
)
from api.recommendation_verifier import (
    INGREDIENT_NOT_IN_RECIPE,
    resolve_claim_name,
)
from tests.p3.helpers import catalogue


@pytest.fixture(scope="module")
def data():
    return default_canonical_data()


class TestPinnedDataset:
    def test_catalogue_has_exactly_448_rows(self, data):
        assert EXPECTED_INGREDIENT_COUNT == 448
        assert len(data.catalogue) == EXPECTED_INGREDIENT_COUNT

    def test_catalogue_matches_the_m0_snapshot(self, data):
        """p3/eval/catalogue.json was derived from the same CSV; they must agree."""
        import json

        snapshot = json.loads(
            (DATASET_DIR.parents[1] / "p3" / "eval" / "catalogue.json").read_text(
                encoding="utf-8"
            )
        )
        assert snapshot["count"] == len(data.catalogue)
        assert {int(x["id"]): x["name"] for x in snapshot["ingredients"]} == dict(
            data.catalogue.names
        )

    def test_every_recipe_requirement_is_in_the_catalogue(self, data):
        assert data.recipes, "dataset has no recipes"
        for r in data.recipes.values():
            assert r.requirements, f"recipe {r.recipe_id} has no ingredients"
            for req in r.requirements:
                assert req.ingredient_id in data.catalogue
                assert req.name == data.catalogue.name_of(req.ingredient_id)

    def test_version_is_a_content_hash_and_stable(self, data):
        again = load_canonical_data(DATASET_DIR)
        assert data.version.startswith("dataset-sha256:")
        assert again.version == data.version

    def test_version_changes_when_the_export_changes(self, tmp_path, data):
        for name in (
            "ingredients-supabase.csv",
            "recipes-supabase.csv",
            "recipe_ingredient_map-supabase.csv",
        ):
            (tmp_path / name).write_bytes((DATASET_DIR / name).read_bytes())
        with (tmp_path / INGREDIENTS_CSV).open("a", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerow([9999] + ["Drift"] + [""] * 14)
        drifted = load_canonical_data(tmp_path)
        assert len(drifted.catalogue) == EXPECTED_INGREDIENT_COUNT + 1
        assert drifted.version != data.version


class TestAliases:
    def test_normalisation_is_case_and_whitespace_only(self):
        assert normalize_name("  Olive   OIL ") == "olive oil"
        assert normalize_name("Eggs") != normalize_name("Egg")

    def test_alias_group_is_exact_after_normalisation(self):
        cat = catalogue()
        assert cat.alias_group(6) == frozenset({6, 7})
        assert cat.alias_group(1) == frozenset({1})

    def test_real_catalogue_has_duplicate_names_grouped(self, data):
        groups = {data.catalogue.alias_group(i) for i in data.catalogue.names}
        multi = [g for g in groups if len(g) > 1]
        assert multi, "expected the export's duplicate names (e.g. olive oil) to group"
        for g in multi:
            assert len({normalize_name(data.catalogue.name_of(i)) for i in g}) == 1

    def test_duplicate_ids_are_rejected(self):
        with pytest.raises(ValueError):
            IngredientCatalogue.from_rows([(1, "A"), (1, "B")], version="x")


class TestFullCatalogueSweep:
    """Every asserted ingredient name, against the complete 448-row catalogue."""

    def test_every_canonical_requirement_name_resolves_to_itself(self, data):
        checked = 0
        for r in data.recipes.values():
            for req in r.requirements:
                iid, code = resolve_claim_name(req.name, r, data.catalogue)
                assert code is None, (r.recipe_id, req.name, code)
                assert data.catalogue.alias_group(iid) == data.catalogue.alias_group(
                    req.ingredient_id
                )
                checked += 1
        assert checked == sum(len(r.requirements) for r in data.recipes.values())

    def test_every_catalogue_name_resolves_or_is_flagged_not_in_recipe(self, data):
        r = data.recipes[min(data.recipes)]
        recipe_groups = {data.catalogue.alias_group(i) for i in r.ingredient_ids}
        seen = 0
        for iid, name in data.catalogue.names.items():
            resolved, code = resolve_claim_name(name, r, data.catalogue)
            if data.catalogue.alias_group(iid) in recipe_groups:
                assert code is None and resolved in r.ingredient_ids
            else:
                assert code == INGREDIENT_NOT_IN_RECIPE, (iid, name)
            seen += 1
        assert seen == EXPECTED_INGREDIENT_COUNT
