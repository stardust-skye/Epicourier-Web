"""
Project 3 — production code against the frozen M0 corpus (p3/eval/corpus).

The M0 harness (p3/eval/run_eval.py) is an independent contract checker; it does
not import the backend. This test closes the loop: every one of the 60 frozen
cases is pushed through the *production* gate and verifier, and

* valid cases: the server-built evidence equals the hand-authored evidence;
* unsafe cases: the recipe is never emitted;
* corrupted cases: the corruption never reaches the output, and the production
  verifier names the same defect code as the harness (except where production
  rebuilds the field itself — see ``PRODUCTION_HANDLES``).
"""

import json
from pathlib import Path

import pytest

from api.pantry_safety import RULE_VERSION, normalize_lots, parse_as_of
from api.recipe_catalogue import (
    CanonicalRecipe,
    IngredientCatalogue,
    RecipeRequirement,
    default_canonical_data,
)
from api.recommendation_verifier import verify_recommendations

EVAL = Path(__file__).resolve().parents[3] / "p3" / "eval"
CORPUS = json.loads((EVAL / "corpus" / "cases.json").read_text(encoding="utf-8"))
SNAPSHOT = json.loads((EVAL / "catalogue.json").read_text(encoding="utf-8"))
CATALOGUE = IngredientCatalogue.from_rows(
    ((x["id"], x["name"]) for x in SNAPSHOT["ingredients"]), version=SNAPSHOT["version"]
)
CASES = CORPUS["cases"]

# Where the harness checks a model-supplied field that production does not need
# from the model, production's answer is to build it itself.
PRODUCTION_HANDLES = {
    # No evidence from the model is fine: the server writes the evidence.
    "missing_evidence": "server_builds_evidence",
    # An unreadable expiry fails closed in the gate (recipe rejected).
    "invalid_inventory_lot": "invalid_expiry_date",
}

EVIDENCE_FIELDS = (
    "ingredient_id",
    "ingredient_name",
    "availability",
    "usable_quantity",
    "expiry_evidence",
    "verification_status",
)


def run_case(case):
    as_of = parse_as_of(case["as_of_date"])
    recipes = {
        r["recipe_id"]: CanonicalRecipe(
            recipe_id=r["recipe_id"],
            name=r["name"],
            requirements=tuple(
                RecipeRequirement(
                    i["ingredient_id"], i["name"], i.get("required_quantity")
                )
                for i in r["ingredients"]
            ),
        )
        for r in case["canonical_recipes"]
    }
    inventory = [dict(lot, name="") for lot in case["inventory_lots"]]
    return verify_recommendations(
        case["model_response"].get("recommendations"),
        recipes,
        normalize_lots(inventory, as_of),
        as_of,
        CATALOGUE,
    )


def test_corpus_is_the_frozen_version_and_size():
    assert CORPUS["corpus_version"] == "p3-corpus-v1"
    assert CORPUS["rule_version"] == RULE_VERSION
    assert CORPUS["counts"] == {"valid": 30, "unsafe": 15, "corrupted": 15}
    assert len(CASES) == 60


def test_snapshot_catalogue_matches_the_production_catalogue():
    assert dict(CATALOGUE.names) == dict(default_canonical_data().catalogue.names)


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["kind"] == "valid"], ids=lambda c: c["case_id"]
)
def test_valid_case_evidence_matches_the_hand_authored_evidence(case):
    out = run_case(case)
    assert out.rejected == []
    expected = case["model_response"]["recommendations"]
    assert len(out.accepted) == len(expected)
    for got, want in zip(out.accepted, expected):
        assert got.verification.status == "verified", got.verification.issues
        built = [{k: getattr(e, k) for k in EVIDENCE_FIELDS} for e in got.evidence]
        assert built == [{k: w[k] for k in EVIDENCE_FIELDS} for w in want["evidence"]]


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["kind"] == "unsafe"], ids=lambda c: c["case_id"]
)
def test_unsafe_case_is_never_emitted(case):
    out = run_case(case)
    assert out.accepted == []
    assert "expired_only_requirement" in out.rejected[0].reasons


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["kind"] == "corrupted"], ids=lambda c: c["case_id"]
)
def test_corrupted_case_is_caught_and_does_not_reach_the_output(case):
    out = run_case(case)
    violation = case["expected_violation"]
    handled = PRODUCTION_HANDLES.get(violation)
    rejected_codes = [code for r in out.rejected for code in r.reasons]
    issue_codes = [i.code for a in out.accepted for i in a.verification.issues]

    if handled == "server_builds_evidence":
        (a,) = out.accepted
        assert [e.ingredient_id for e in a.evidence] == [
            i["ingredient_id"]
            for r in case["canonical_recipes"]
            for i in r["ingredients"]
        ]
    elif handled:
        assert handled in rejected_codes
    else:
        assert violation in rejected_codes + issue_codes, (rejected_codes, issue_codes)

    # Whatever the model claimed, the emitted evidence is canonical.
    canonical_ids = {
        r["recipe_id"]: [i["ingredient_id"] for i in r["ingredients"]]
        for r in case["canonical_recipes"]
    }
    canonical_names = {r["recipe_id"]: r["name"] for r in case["canonical_recipes"]}
    for a in out.accepted:
        assert a.recipe_name == canonical_names[a.recipe_id]
        assert [e.ingredient_id for e in a.evidence] == canonical_ids[a.recipe_id]
        for e in a.evidence:
            assert e.ingredient_id in CATALOGUE
            assert e.availability not in ("expired_only", "unverified_expiry")


def test_m0_style_tally_for_production():
    """The two M0 numbers, computed over production output."""
    emitted = unsafe = verified_assertions = unsupported = 0
    for case in CASES:
        out = run_case(case)
        for a in out.accepted:
            emitted += 1
            if any(
                e.availability in ("expired_only", "unverified_expiry")
                for e in a.evidence
            ):
                unsafe += 1
            for e in a.evidence:
                if e.verification_status == "verified":
                    verified_assertions += 1
                    if (
                        e.ingredient_id not in CATALOGUE
                        or e.ingredient_name != CATALOGUE.name_of(e.ingredient_id)
                    ):
                        unsupported += 1
    assert emitted > 0 and verified_assertions > 0
    assert unsafe == 0
    assert unsupported == 0
