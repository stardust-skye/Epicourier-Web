"""
Project 3 M3 — model output verification (api/recommendation_verifier.py).

Each test hands the verifier a hand-written model proposal and checks the policy
table in the module docstring: what is rejected, what is repaired, and that
nothing the model wrote reaches the evidence.
"""

import pytest

from api.pantry_safety import normalize_lots
from api.recommendation_verifier import (
    AVAILABILITY_STATUS_MISMATCH,
    CANONICAL_NAME_MISMATCH,
    DUPLICATE_EVIDENCE,
    DUPLICATE_RECIPE,
    EXCEEDS_REQUESTED_COUNT,
    EXPIRING_CLAIM_MISMATCH,
    EXPIRY_EVIDENCE_MISMATCH,
    INCOMPLETE_RECIPE_EVIDENCE,
    INGREDIENT_NOT_IN_CATALOGUE,
    INGREDIENT_NOT_IN_RECIPE,
    MALFORMED_CLAIMS,
    MALFORMED_EVIDENCE,
    MALFORMED_RECOMMENDATION,
    MALFORMED_RESPONSE,
    MISSING_VERIFICATION_STATUS,
    REASON_MENTIONS_UNLISTED_INGREDIENT,
    RECIPE_NAME_MISMATCH,
    UNKNOWN_RECIPE_ID,
    UNSUPPORTED_VERIFIED_ASSERTION,
    USABLE_QUANTITY_MISMATCH,
    canonical_reason,
    resolve_claim_name,
    summarize,
    unlisted_ingredient_mentions,
    verify_recommendations,
    verify_shopping_suggestions,
)
from tests.p3.helpers import AS_OF, catalogue, day, lot, recipe

CAT = catalogue()
OMELETTE = recipe(100, "Omelette", [1, 2, 3], CAT)  # Eggs, Butter, Milk
PANCAKES = recipe(200, "Pancakes", [1, 3, 4], CAT)  # Eggs, Milk, Plain Flour
OIL_DISH = recipe(300, "Oil Dish", [6, 5], CAT)  # Olive Oil, Salt
SUPPLIED = {r.recipe_id: r for r in (OMELETTE, PANCAKES, OIL_DISH)}

# Eggs expiring soon, butter without a date, milk absent, flour present.
PANTRY = [
    lot(1, 6, day(1), name="Eggs"),
    lot(2, 250, None, name="Butter", unit="g"),
    lot(4, 1, day(30), name="Plain Flour", unit="kg"),
]


def proposal(recipe_id=100, recipe_name="Omelette", **extra):
    rec = {
        "recipe_id": recipe_id,
        "recipe_name": recipe_name,
        "match_score": 99,
        "ingredients_available": [],
        "ingredients_missing": [],
        "expiring_ingredients_used": [],
        "reason": "A quick dish.",
    }
    rec.update(extra)
    return rec


def verify(recs, lots=PANTRY, **kw):
    return verify_recommendations(
        recs, SUPPLIED, normalize_lots(lots, AS_OF), AS_OF, CAT, **kw
    )


def codes(verified):
    return [i.code for i in verified.verification.issues]


# --------------------------------------------------
# Honest proposals pass untouched
# --------------------------------------------------
class TestHonestProposal:
    def test_accurate_claims_are_verified_and_keep_the_model_reason(self):
        out = verify(
            [
                proposal(
                    ingredients_available=["Eggs", "Butter"],
                    ingredients_missing=["Milk"],
                    expiring_ingredients_used=["Eggs"],
                    reason="Uses your eggs before they go off.",
                )
            ]
        )
        (v,) = out.accepted
        assert v.verification.status == "verified"
        assert v.verification.reason_source == "model"
        assert v.reason == "Uses your eggs before they go off."
        assert out.rejected == []

    def test_lists_and_score_come_from_evidence_not_the_model(self):
        (v,) = verify([proposal(match_score=3)]).accepted
        assert v.ingredients_available == ["Eggs", "Butter"]
        assert v.ingredients_missing == ["Milk"]
        assert v.expiring_ingredients_used == ["Eggs"]
        assert v.match_score == 77  # round(2/3*100) + 10 for one expiring item

    def test_evidence_covers_every_canonical_ingredient(self):
        (v,) = verify([proposal()]).accepted
        assert [e.ingredient_id for e in v.evidence] == [1, 2, 3]
        eggs = v.evidence[0]
        assert eggs.availability == "available"
        assert eggs.usable_quantity == 6
        assert eggs.expiry_evidence == [day(1)]
        assert eggs.expiring_soon
        assert eggs.verification_status == "verified"
        assert v.evidence[2].availability == "missing"

    def test_case_and_whitespace_differences_resolve(self):
        (v,) = verify([proposal(ingredients_available=["  eggs ", "BUTTER"])]).accepted
        assert v.verification.status == "verified"

    def test_inventory_name_resolves_through_the_users_own_row(self):
        lots = [lot(7, 1, None, name="My good oil"), lot(5, 1, None, name="Salt")]
        (v,) = verify(
            [proposal(300, "Oil Dish", ingredients_available=["My good oil", "Salt"])],
            lots,
        ).accepted
        assert v.verification.status == "verified"
        assert (
            v.evidence[1].ingredient_id == 6
            and v.evidence[1].availability == "available"
        )


# --------------------------------------------------
# Rejections
# --------------------------------------------------
class TestRejections:
    def test_unknown_recipe_id_is_rejected(self):
        out = verify([proposal(recipe_id=999999)])
        assert out.accepted == []
        assert out.rejected[0].reasons == [UNKNOWN_RECIPE_ID]

    def test_known_but_unsupplied_recipe_is_rejected_with_gate_reason(self):
        hidden = recipe(400, "Hidden", [3], CAT)
        out = verify_recommendations(
            [proposal(400, "Hidden")],
            SUPPLIED,
            normalize_lots([lot(3, 1, day(-1))], AS_OF),
            AS_OF,
            CAT,
            known_recipes={400: hidden},
        )
        assert out.rejected[0].reasons == [
            UNKNOWN_RECIPE_ID,
            "expired_only_requirement",
        ]

    def test_expired_only_recipe_is_rejected_even_when_supplied(self):
        """Regression: the model ignores the prompt's NEVER rule."""
        lots = PANTRY + [lot(3, 1, day(-1), name="Milk")]
        out = verify([proposal(ingredients_available=["Eggs", "Butter", "Milk"])], lots)
        assert out.accepted == []
        assert out.rejected[0].recipe_id == 100
        assert out.rejected[0].reasons == ["expired_only_requirement"]

    def test_invalid_expiry_date_recipe_is_rejected(self):
        lots = PANTRY + [lot(3, 1, "next week", name="Milk")]
        out = verify([proposal()], lots)
        assert out.rejected[0].reasons == ["invalid_expiry_date"]

    def test_duplicate_recipe_keeps_only_the_first(self):
        out = verify([proposal(), proposal()])
        assert len(out.accepted) == 1
        assert out.rejected[0].reasons == [DUPLICATE_RECIPE]

    def test_surplus_beyond_requested_count_is_rejected(self):
        out = verify([proposal(), proposal(200, "Pancakes")], max_results=1)
        assert [v.recipe_id for v in out.accepted] == [100]
        assert out.rejected[0].reasons == [EXCEEDS_REQUESTED_COUNT]

    @pytest.mark.parametrize("raw", [None, "nope", {"recipe_id": 100}, 42])
    def test_non_list_recommendations_are_a_malformed_response(self, raw):
        out = verify(raw)
        assert out.accepted == [] and out.rejected[0].reasons == [MALFORMED_RESPONSE]

    @pytest.mark.parametrize(
        "item",
        [
            "Omelette",
            100,
            None,
            {"recipe_name": "Omelette"},
            {"recipe_id": "abc"},
            {"recipe_id": True},
        ],
    )
    def test_malformed_items_are_rejected_without_aborting_the_rest(self, item):
        out = verify([item, proposal()])
        assert [v.recipe_id for v in out.accepted] == [100]
        assert out.rejected[0].reasons == [MALFORMED_RECOMMENDATION]

    def test_string_recipe_id_is_accepted(self):
        assert [v.recipe_id for v in verify([proposal(recipe_id="100")]).accepted] == [
            100
        ]


# --------------------------------------------------
# Repairs
# --------------------------------------------------
class TestRepairs:
    def test_wrong_recipe_name_is_replaced_by_the_canonical_one(self):
        (v,) = verify([proposal(recipe_name="Fancy Omelette")]).accepted
        assert v.recipe_name == "Omelette"
        assert codes(v) == [RECIPE_NAME_MISMATCH]
        assert v.verification.status == "repaired"
        # A name slip alone does not discredit the reason text.
        assert v.verification.reason_source == "model"

    def test_hallucinated_ingredient_not_in_recipe(self):
        (v,) = verify([proposal(ingredients_available=["Marzipan"])]).accepted
        assert codes(v) == [INGREDIENT_NOT_IN_RECIPE]
        assert "Marzipan" not in v.ingredients_available
        assert all(e.ingredient_name != "Marzipan" for e in v.evidence)

    def test_hallucinated_ingredient_not_in_catalogue(self):
        (v,) = verify([proposal(ingredients_available=["Unicorn Dust"])]).accepted
        assert codes(v) == [INGREDIENT_NOT_IN_CATALOGUE]

    def test_near_miss_name_is_not_upgraded_to_a_match(self):
        (v,) = verify([proposal(ingredients_available=["Egg"])]).accepted
        assert codes(v) == [INGREDIENT_NOT_IN_CATALOGUE]

    def test_claiming_a_missing_ingredient_is_available(self):
        (v,) = verify([proposal(ingredients_available=["Milk"])]).accepted
        assert codes(v) == [AVAILABILITY_STATUS_MISMATCH]
        assert v.ingredients_missing == ["Milk"]

    def test_claiming_a_held_ingredient_is_missing(self):
        (v,) = verify([proposal(ingredients_missing=["Butter"])]).accepted
        assert codes(v) == [AVAILABILITY_STATUS_MISMATCH]

    def test_claiming_a_dateless_ingredient_is_expiring(self):
        (v,) = verify([proposal(expiring_ingredients_used=["Butter"])]).accepted
        assert codes(v) == [EXPIRING_CLAIM_MISMATCH]
        assert v.expiring_ingredients_used == ["Eggs"]

    def test_claim_lists_of_the_wrong_type(self):
        (v,) = verify(
            [proposal(ingredients_available="Eggs", ingredients_missing=[3])]
        ).accepted
        assert codes(v) == [MALFORMED_CLAIMS, MALFORMED_CLAIMS]

    def test_any_claim_issue_replaces_the_reason_with_a_canonical_one(self):
        (v,) = verify(
            [
                proposal(
                    ingredients_available=["Milk"],
                    reason="You have milk, eggs and butter!",
                )
            ]
        ).accepted
        assert v.verification.reason_source == "canonical"
        assert v.reason == canonical_reason(v.assessment)
        assert "Milk" in v.reason and "Still needed" in v.reason

    def test_reason_prose_mentioning_an_unlisted_ingredient_is_caught(self):
        (v,) = verify([proposal(reason="Finish it with a little marzipan.")]).accepted
        assert codes(v) == [REASON_MENTIONS_UNLISTED_INGREDIENT]
        assert "marzipan" not in v.reason.lower()

    def test_empty_reason_falls_back_to_canonical(self):
        (v,) = verify([proposal(reason="   ")]).accepted
        assert v.verification.status == "verified"
        assert v.verification.reason_source == "canonical"


class TestProseScan:
    def test_word_inside_a_recipe_ingredient_is_not_flagged(self):
        r = recipe(1, "Toast", [10], CAT)  # Salted Butter
        assert unlisted_ingredient_mentions("Rich salted butter on toast", r, CAT) == []

    def test_longer_unlisted_name_is_reported_once(self):
        r = recipe(1, "Toast", [1], CAT)
        assert unlisted_ingredient_mentions("Spread salted butter", r, CAT) == [
            "salted butter"
        ]

    def test_partial_words_do_not_match(self):
        r = recipe(1, "Toast", [1], CAT)
        assert unlisted_ingredient_mentions("A saltier, buttery finish", r, CAT) == []

    def test_no_catalogue_means_no_scan(self):
        assert unlisted_ingredient_mentions("marzipan", OMELETTE, None) == []


# --------------------------------------------------
# Optional model-supplied evidence (the M0 contract shape)
# --------------------------------------------------
def good_evidence():
    return [
        {
            "ingredient_id": 1,
            "ingredient_name": "Eggs",
            "availability": "available",
            "usable_quantity": 6,
            "expiry_evidence": [day(1)],
            "verification_status": "verified",
        },
        {
            "ingredient_id": 2,
            "ingredient_name": "Butter",
            "availability": "available",
            "usable_quantity": 250,
            "expiry_evidence": [],
            "verification_status": "verified",
        },
        {
            "ingredient_id": 3,
            "ingredient_name": "Milk",
            "availability": "missing",
            "usable_quantity": 0,
            "expiry_evidence": [],
            "verification_status": "verified",
        },
    ]


class TestModelEvidence:
    def test_accurate_model_evidence_is_accepted(self):
        (v,) = verify([proposal(evidence=good_evidence())]).accepted
        assert v.verification.status == "verified"

    @pytest.mark.parametrize(
        "mutate, code",
        [
            (lambda e: e[0].update(usable_quantity=999), USABLE_QUANTITY_MISMATCH),
            (
                lambda e: e[0].update(expiry_evidence=[day(-1)]),
                EXPIRY_EVIDENCE_MISMATCH,
            ),
            (
                lambda e: e[2].update(availability="available"),
                AVAILABILITY_STATUS_MISMATCH,
            ),
            (
                lambda e: e[1].update(ingredient_name="Margarine"),
                CANONICAL_NAME_MISMATCH,
            ),
            (lambda e: e[0].pop("verification_status"), MISSING_VERIFICATION_STATUS),
            (lambda e: e.append(dict(e[0])), DUPLICATE_EVIDENCE),
            (lambda e: e.pop(), INCOMPLETE_RECIPE_EVIDENCE),
            (
                lambda e: e[0].update(usable_quantity="lots"),
                "malformed_usable_quantity",
            ),
        ],
    )
    def test_each_corruption_is_caught(self, mutate, code):
        ev = good_evidence()
        mutate(ev)
        (v,) = verify([proposal(evidence=ev)]).accepted
        assert code in codes(v)
        assert v.verification.status == "repaired"

    def test_verified_claim_for_a_foreign_ingredient(self):
        ev = good_evidence() + [
            {
                "ingredient_id": 9,
                "ingredient_name": "Marzipan",
                "availability": "available",
                "usable_quantity": 1,
                "expiry_evidence": [],
                "verification_status": "verified",
            }
        ]
        (v,) = verify([proposal(evidence=ev)]).accepted
        assert INGREDIENT_NOT_IN_RECIPE in codes(v)
        assert UNSUPPORTED_VERIFIED_ASSERTION in codes(v)
        assert 9 not in [e.ingredient_id for e in v.evidence]

    def test_unknown_catalogue_id(self):
        ev = good_evidence() + [
            {
                "ingredient_id": 424242,
                "ingredient_name": "?",
                "availability": "available",
                "usable_quantity": 1,
                "expiry_evidence": [],
                "verification_status": "unverified",
            }
        ]
        (v,) = verify([proposal(evidence=ev)]).accepted
        assert INGREDIENT_NOT_IN_CATALOGUE in codes(v)
        assert UNSUPPORTED_VERIFIED_ASSERTION not in codes(
            v
        )  # it was not claimed verified

    @pytest.mark.parametrize(
        "bad", ["not a list", {"a": 1}, ["x"], [{"ingredient_id": "x"}]]
    )
    def test_malformed_evidence(self, bad):
        (v,) = verify([proposal(evidence=bad)]).accepted
        assert MALFORMED_EVIDENCE in codes(v)


# --------------------------------------------------
# Shopping suggestions and summaries
# --------------------------------------------------
class TestShoppingAndSummary:
    def test_only_catalogue_names_survive_and_are_canonicalised(self):
        kept, dropped = verify_shopping_suggestions(
            ["milk", "MILK", "Unicorn Dust", 7, "olive oil"], CAT
        )
        assert kept == ["Milk", "Olive Oil"]
        assert dropped == ["Unicorn Dust", "7"]

    def test_non_list_suggestions(self):
        assert verify_shopping_suggestions(None, CAT) == ([], [])
        assert verify_shopping_suggestions("milk", CAT) == ([], ["milk"])

    def test_summary_without_accepted_recipes(self):
        assert "No recipe passed" in summarize([])

    def test_summary_names_recipes_and_expiring_items(self):
        out = verify([proposal()])
        text = summarize(out.accepted)
        assert "Omelette" in text and "Eggs" in text


def test_resolution_prefers_the_recipes_own_alias():
    # "olive  oil" (id 7) is an alias of the recipe's id 6.
    assert resolve_claim_name("Olive  Oil", OIL_DISH, CAT) == (6, None)
    assert resolve_claim_name("", OIL_DISH, CAT) == (None, MALFORMED_CLAIMS)
